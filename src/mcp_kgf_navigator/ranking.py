"""Two ways to rank how nodes are connected that, unlike the fewest-relationships Steiner tree,
are not drawn to hubs and do not tell one story: degree-weighted path counts over metapaths
(DWPC, as in Hetionet / Project Rephetio) and network propagation (random walk with restart). As
in mcp-neo4j-explorer, but read through KGF: neighbors by bind joins (paths.Searcher, which also
turns reified statements into relationships), degrees by the count endpoint. Both work within
one KG."""

from __future__ import annotations

import asyncio
import math
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from mcp_kgf_navigator import nearest
from mcp_kgf_navigator.explorer import MERGED, Explorer, ExplorerError
from mcp_kgf_navigator.paths import Searcher, Step, _step_edge

Key = tuple[str, str]

SAME_AS = "SAME_AS"  # the type of a link between KGs, as the explorer's legend names it

DWPC_MAX_HOPS = 3
DWPC_MAX_PATHS = 20_000  # paths read per length (more: `capped`, the DWPC a lower bound)
DWPC_METAPATHS_SHOWN = 25
READ_CHUNK = 250  # nodes whose neighbors one bind join reads (it reads at most LEVEL_ROWS triples)
READ_PARALLEL = 4
PROPAGATION_ROUND_EDGES = 30_000  # relationships pushed along per round
PROPAGATION_MAX_EDGES = 300_000
PROPAGATION_MAX_ROUNDS = 80
PROPAGATION_MAX_READ = 20_000  # nodes whose neighbors are read, per call
PROPAGATION_BUDGET = 60.0  # seconds
PROPAGATION_EDGES_SHOWN = 2000
NEAREST_MAX_HOPS = 6
NEAREST_LIMIT_MAX = 100
NEAREST_SET_MAX = 5000  # members of a set narrowed by text (the search reads at most this many)
NEAREST_MAX_READ = 20_000  # nodes whose neighbors are read, per call
NEAREST_MAX_ROWS = 300_000  # relationships read in all
NEAREST_LEVEL_NODES = 5000  # nodes a level reads through; the rest are left (like hubs)
NEAREST_LEVEL_ROWS = 150_000  # and the relationships one level reads
NEAREST_HUB_TYPE_SHARE = 0.6  # a predicate this much of a level is not searched through
NEAREST_HUB_TYPE_MIN = 5_000  # but only from this many relationships on: small levels are kept whole
NEAREST_DAMPING = 0.4  # degree penalty of the members' ranking (as in ranked_paths)
NEAREST_RANK_READ = 200  # members whose own degree is read for that ranking, when they are few
NEAREST_BUDGET = 45.0  # seconds
NEAREST_MAX_NODES = 60  # nodes in between drawn (at least one path per member is)
REVERSE = {"out": "in", "in": "out"}


async def one_kg(ex: Explorer, refs: list[Any], equivalents: bool = False) -> tuple[str, list[str]]:
    """The IRIs of nodes (ids, merged ids or {kg?, label?, identifier}) in one KG: the first
    one's KG that has all of them (a merged node stands for its node in each KG)."""
    options: list[list[Key]] = []
    for r in refs:
        nid = r if isinstance(r, str) else r.get("id") if isinstance(r, dict) else None
        if nid:
            kg, iri = ex.locate(str(nid))
            opts = await ex.copies_of(iri, equivalents) if kg == MERGED else [(kg, iri)]
        elif isinstance(r, dict):
            opts, missing, _ = await ex.resolve_refs(None, [r], r.get("kg"))
            if missing:
                raise ExplorerError(f"No node found for {r!r}")
        else:
            raise ExplorerError(f"Give a node as its id or as {{label, identifier}}, not {r!r}")
        if not opts:
            raise ExplorerError(f"No knowledge graph has {r!r}")
        options.append(opts)
    common = [k for k in dict.fromkeys(k for k, _ in options[0]) if all(any(k2 == k for k2, _ in o) for o in options)]
    if not common:
        kgs = sorted({k for o in options for k, _ in o})
        raise ExplorerError(f"The nodes are in different KGs ({', '.join(kgs)}); give nodes of one KG")
    kg = common[0]
    await ex.check_kg(kg)
    return kg, [next(i for k, i in o if k == kg) for o in options]


async def _searcher(ex: Explorer, kg: str, avoid_nodes: list[str] | None, avoid_types: list[str] | None,
                    keep: set[str]) -> tuple[Searcher, list[str]]:
    info = await ex.info(kg)
    avoid: list[str] = []
    for nid in avoid_nodes or []:
        k, iri = ex.locate(nid)
        copies = await ex.copies_of(iri) if k == MERGED else [(k, iri)]
        avoid += [i for k2, i in copies if k2 == kg and i not in keep]
    preds = {p for t in avoid_types or [] if (p := ex.predicate_iri(info, t))}
    return Searcher(ex, {(kg, i) for i in avoid}, {kg: preds}, None, {(kg, i) for i in keep}), avoid


async def _read(s: Searcher, kg: str, iris: list[str]) -> None:
    """Read the neighbors of `iris` in chunks, so that no bind join is cut off."""
    todo = [i for i in dict.fromkeys(iris) if (kg, i) not in s.adj]
    sem = asyncio.Semaphore(READ_PARALLEL)

    async def one(chunk: list[str]) -> None:
        async with sem:
            await s.neighbors(kg, chunk)

    await asyncio.gather(*(one(todo[k:k + READ_CHUNK]) for k in range(0, len(todo), READ_CHUNK)))


def _by_other(lst: list[tuple[str, Step]]) -> dict[str, list[Step]]:
    out: dict[str, list[Step]] = {}
    for o, st in lst:
        out.setdefault(o, []).append(st)
    return out


def _direction(step: Step, u: str) -> str:
    """"out" when the step's triple goes from `u` (its subject) to the other end, else "in"."""
    return "out" if step[1] == u else "in"


# ------------------------------------------------------------------------- ranked paths (DWPC)


async def ranked_paths(ex: Explorer, kg: str, s: str, t: str, max_hops: int = 3, w: float = 0.4,
                       paths_shown: int = 20, avoid_nodes: list[str] | None = None,
                       avoid_types: list[str] | None = None) -> dict[str, Any]:
    """Every path of up to `max_hops` relationships between `s` and `t` (IRIs of `kg`), grouped
    by metapath (node classes, predicates and directions along it) and ranked by DWPC."""
    if not 1 <= max_hops <= DWPC_MAX_HOPS:
        raise ExplorerError(f"max_hops must be between 1 and {DWPC_MAX_HOPS}")
    if not 0 <= w <= 1:
        raise ExplorerError("damping must be between 0 and 1")
    if s == t:
        raise ExplorerError("source and target are the same node")
    info = await ex.info(kg)
    srch, avoided = await _searcher(ex, kg, avoid_nodes, avoid_types, {s, t})
    await _read(srch, kg, [s, t])
    bs, bt = _by_other(srch.adj[(kg, s)]), _by_other(srch.adj[(kg, t)])

    rows: list[tuple[tuple[str, ...], tuple[Step, ...]]] = []  # (nodes, steps)
    capped: set[int] = set()  # lengths whose paths were cut off

    def add(nodes: tuple[str, ...], steps: tuple[Step, ...]) -> bool:
        if sum(1 for n, _ in rows if len(n) == len(nodes)) >= DWPC_MAX_PATHS:
            capped.add(len(steps))
            return False
        rows.append((nodes, steps))
        return True

    for st in bs.get(t, []):
        add((s, t), (st,))
    mids = [a for a in bs if a not in (s, t)]
    if max_hops >= 2:
        for a in mids:
            for st1 in bs[a]:
                for st2 in bt.get(a, []):
                    add((s, a, t), (st1, st2))
    if max_hops >= 3:
        await _read(srch, kg, mids)
        done = False
        for a in mids:
            for b, sts in _by_other(srch.adj.get((kg, a), [])).items():
                if b in (s, t, a) or b not in bt:
                    continue
                for st1 in bs[a]:
                    for st2 in sts:
                        for st3 in bt[b]:
                            if not add((s, a, b, t), (st1, st2, st3)):
                                done = True
                                break
                        if done:
                            break
                    if done:
                        break
                if done:
                    break
            if done:
                break

    # Metapaths: the main class of each node, and per step the predicate and its direction.
    inner = list(dict.fromkeys(n for nodes, _ in rows for n in nodes[1:-1]))
    types, _ = await ex.types_of(kg, list(dict.fromkeys([s, t, *inner])))
    main = {i: ex.primary_label(info, ts) for i, ts in types.items()}
    groups: dict[tuple, list[dict[str, Any]]] = {}
    seen: set[tuple] = set()
    for nodes, steps in rows:
        dirs = tuple(_direction(st, nodes[i]) for i, st in enumerate(steps))
        mp = (tuple(main.get(n) for n in nodes), tuple(st[2] for st in steps), dirs)
        if (mp, nodes) in seen:  # parallel relationships of one kind: one path
            continue
        seen.add((mp, nodes))
        groups.setdefault(mp, []).append({"nodes": nodes, "steps": steps})

    # Degrees: per node and (predicate, direction from it), its triples of that kind (the count
    # endpoint), and at least the ones read (a reified relationship is no direct triple).
    need: dict[tuple[str, str], set[str]] = {}
    for (_, preds, dirs), prs in groups.items():
        for i, (p, d) in enumerate(zip(preds, dirs)):
            need.setdefault((p, d), set()).update(r["nodes"][i] for r in prs)
            need.setdefault((p, REVERSE[d]), set()).update(r["nodes"][i + 1] for r in prs)
    keys = list(need)
    counted = await asyncio.gather(*(ex.kgf.count_each(kg, "s" if d == "out" else "o", sorted(need[(p, d)]), p)
                                     for p, d in keys))
    deg: dict[tuple[str, str], dict[str, int]] = {k: dict(zip(sorted(need[k]), c)) for k, c in zip(keys, counted)}
    for (p, d), byn in deg.items():
        for n in byn:
            read = srch.adj.get((kg, n))
            if read is not None:
                byn[n] = max(byn[n], sum(1 for _, st in read if st[2] == p and _direction(st, n) == d))
            byn[n] = max(byn[n], 1)

    scored = []
    for mp, prs in groups.items():
        _, preds, dirs = mp
        for r in prs:
            pdp = 1.0
            for i, (p, d) in enumerate(zip(preds, dirs)):
                du, dv = deg[(p, d)][r["nodes"][i]], deg[(p, REVERSE[d])][r["nodes"][i + 1]]
                pdp *= (float(du) * dv) ** -w
            r["pdp"] = pdp
        prs.sort(key=lambda r: -r["pdp"])
        scored.append({"mp": mp, "rows": prs, "dwpc": sum(r["pdp"] for r in prs)})

    def text(mp: tuple) -> str:
        labels, preds, dirs = mp
        out = [labels[0] or "*"]
        for i, (p, d) in enumerate(zip(preds, dirs)):
            rel = f"[{ex.type_name(info, p)}]"
            out.append(f"-{rel}->" if d == "out" else f"<-{rel}-")
            out.append(labels[i + 1] or "*")
        return " ".join(out)

    scored.sort(key=lambda e: (-e["dwpc"], len(e["mp"][1]), text(e["mp"])))
    shown = scored[:DWPC_METAPATHS_SHOWN]

    # The paths shown: the best of each top metapath, then the best overall.
    chosen: dict[int, tuple[int, dict[str, Any]]] = {}
    for k, e in enumerate(shown[: max(1, paths_shown // 2)]):
        if e["rows"]:
            chosen[id(e["rows"][0])] = (k, e["rows"][0])
    for k, r in sorted(((k, r) for k, e in enumerate(shown) for r in e["rows"][:paths_shown]), key=lambda x: -x[1]["pdp"]):
        if len(chosen) >= paths_shown:
            break
        chosen.setdefault(id(r), (k, r))
    paths = sorted(chosen.values(), key=lambda x: -x[1]["pdp"])
    iris = list(dict.fromkeys([s, t, *(n for _, r in paths for n in r["nodes"])]))
    got = await ex.nodes(kg, iris)
    nodes = [dict(got[i], terminal=i in (s, t)) for i in iris if i in got]
    edges: dict[str, dict[str, Any]] = {}
    path_out = []
    for k, r in paths:
        ids = []
        for st in r["steps"]:
            e = _step_edge(ex, st)
            e["type"] = ex.type_name(info, e["predicate"])
            edges[e["id"]] = e
            ids.append(e["id"])
        path_out.append({"metapath": k, "pdp": r["pdp"], "nodes": [ex.node_id(kg, n) for n in r["nodes"]], "edges": ids})
    sid, tid = ex.node_id(kg, s), ex.node_id(kg, t)
    metapaths = [{"metapath": text(e["mp"]), "labels": list(e["mp"][0]),
                  "types": [[ex.type_name(info, p)] for p in e["mp"][1]], "predicates": list(e["mp"][1]),
                  "directions": list(e["mp"][2]), "length": len(e["mp"][1]), "paths": len(e["rows"]),
                  "capped": len(e["mp"][1]) in capped or any((kg, n) in srch.cut for r in e["rows"] for n in r["nodes"][:-1]),
                  "dwpc": e["dwpc"]} for e in shown]
    result: dict[str, Any] = {
        "kg": kg, "source": sid, "target": tid, "terminals": [sid, tid], "damping": w, "discovered": True,
        "max_hops": max_hops, "metapaths": metapaths, "metapath_count": len(scored),
        "path_count": sum(len(e["rows"]) for e in scored), "paths": path_out,
        "nodes": nodes, "edges": list(edges.values()), "groups": [[sid, tid]] if paths else [[sid], [tid]],
        "timed_out": [], "label_colors": await ex.colors_for(nodes),
    }
    if srch.cut:
        result["hubs_cut"] = len(srch.cut)
    if avoided or avoid_types:
        result["avoided"] = {"nodes": [ex.node_id(kg, i) for i in avoided], "types": list(avoid_types or [])}
    return result


# ------------------------------------------------------------------------- propagation


@dataclass
class Propagation:
    """Personalized PageRank estimates `p` (a lower bound at every node, within epsilon times
    its degree), the weight not yet spread (`residual`), and the degrees read."""

    p: dict[str, float] = field(default_factory=dict)
    residual: dict[str, float] = field(default_factory=dict)
    degree: dict[str, int] = field(default_factory=dict)
    rounds: int = 0
    pushes: int = 0
    edges_read: int = 0
    stopped: str | None = None
    # Per node reached, the node that passed it the most weight in one push among those reached
    # before it, so following `parent` always ends at a seed: the main channel of the flow.
    parent: dict[str, str] = field(default_factory=dict)

    def trace(self, v: str, max_steps: int = 12) -> list[str]:
        path = [v]
        while path[-1] in self.parent and len(path) <= max_steps:
            path.append(self.parent[path[-1]])
        return path


async def propagate(seeds: list[str], s: Searcher, kg: str, restart: float, epsilon: float, deadline: float,
                    reads: list[int]) -> Propagation:
    """Random walk with restart to the `seeds` (equal weight each), by pushes (Andersen-Chung-Lang):
    a node whose residual weight is at least `epsilon` times its degree keeps `restart` of it
    and passes the rest to its neighbors, equally per relationship. A node's degree is its
    neighbors, read when its residual first reaches `epsilon`. Each round pushes the nodes with
    the most residual weight per relationship; it stops when no node qualifies, or at a limit."""
    out = Propagation(residual={x: 1.0 / len(seeds) for x in seeds})
    r, deg, parent = out.residual, out.degree, out.parent
    order = {x: 0 for x in seeds}
    best: dict[str, float] = {}
    touched, ready = set(seeds), set()
    while True:
        need = [u for u in touched if r[u] >= epsilon and u not in deg]
        if need:
            fresh = [u for u in need if (kg, u) not in s.adj]
            if reads[0] + len(fresh) > PROPAGATION_MAX_READ:
                out.stopped = f"read the neighbors of {reads[0]:,} nodes"
                return out
            reads[0] += len(fresh)
            await _read(s, kg, need)
            for u in need:
                deg[u] = len(s.adj.get((kg, u), []))
        for u in touched:
            if deg.get(u) and r[u] >= epsilon * deg[u]:
                ready.add(u)
            else:
                ready.discard(u)
        touched = set()
        if not ready:
            return out
        if out.edges_read >= PROPAGATION_MAX_EDGES:
            out.stopped = f"read {out.edges_read:,} relationships"
            return out
        if out.rounds >= PROPAGATION_MAX_ROUNDS:
            out.stopped = f"{out.rounds} rounds"
            return out
        if time.monotonic() > deadline:
            out.stopped = f"{PROPAGATION_BUDGET:.0f} seconds"
            return out
        batch, size = [], 0
        for u in sorted(ready, key=lambda u: -r[u] / deg[u]):
            if batch and size + deg[u] > PROPAGATION_ROUND_EDGES:
                break
            batch.append(u)
            size += deg[u]
        out.rounds += 1
        for u in batch:
            x = r[u]
            r[u] = 0.0
            touched.add(u)
            out.p[u] = out.p.get(u, 0.0) + restart * x
            vs = [v for v, _ in s.adj.get((kg, u), [])]
            out.pushes += 1
            out.edges_read += len(vs)
            share = (1 - restart) * x / len(vs)
            here = order[u]
            for v, k in Counter(vs).items():
                got = share * k
                r[v] = r.get(v, 0.0) + got
                touched.add(v)
                if v not in order:
                    order[v] = len(order)
                if order[v] > here and got > best.get(v, 0.0):
                    best[v], parent[v] = got, u
        await asyncio.sleep(0)


async def network_propagation(ex: Explorer, kg: str, a: list[str], b: list[str], restart: float = 0.3,
                              epsilon: float = 1e-4, limit: int = 25, avoid_nodes: list[str] | None = None,
                              avoid_types: list[str] | None = None, degree_normalized: bool = True) -> dict[str, Any]:
    """Random walks with restart from the seeds `a` and, if given, from `b` (IRIs of `kg`): the
    nodes most tied to both (or to `a`), with each one's main channel back to a seed of each side."""
    if not 0.05 <= restart <= 0.95:
        raise ExplorerError("restart must be between 0.05 and 0.95")
    if not 1e-6 <= epsilon <= 1e-2:
        raise ExplorerError("epsilon must be between 1e-6 and 1e-2")
    if not 1 <= limit <= 200:
        raise ExplorerError("limit must be between 1 and 200")
    a, b = list(dict.fromkeys(a)), list(dict.fromkeys(b))
    if not a:
        raise ExplorerError("Give at least one seed")
    if set(a) & set(b):
        raise ExplorerError("A node is in both seeds and seeds_b")
    info = await ex.info(kg)
    terminals = set(a) | set(b)
    srch, avoided = await _searcher(ex, kg, avoid_nodes, avoid_types, terminals)
    deadline = time.monotonic() + PROPAGATION_BUDGET
    reads = [0]
    found = list(await asyncio.gather(*(propagate(side, srch, kg, restart, epsilon, deadline, reads)
                                        for side in ([a, b] if b else [a]))))
    # A node's score: its visit probability (what it kept, plus the share of its unspread residual
    # it would keep), by its degree; only nodes whose neighbors were read are scored.
    scores = [{v: (prop.p.get(v, 0.0) + restart * prop.residual.get(v, 0.0)) / (prop.degree[v] if degree_normalized else 1)
               for v in prop.p.keys() | prop.residual.keys() if prop.degree.get(v) and v not in terminals} for prop in found]
    pct = []
    for sc in scores:
        ranked_side = sorted(sc, key=lambda v: -sc[v])
        pct.append({v: 1 - k / len(ranked_side) for k, v in enumerate(ranked_side)})
    if b:
        both = scores[0].keys() & scores[1].keys()
        combined = {v: min(pct[0][v], pct[1][v]) for v in both}
        tie = {v: math.sqrt(scores[0][v] * scores[1][v]) for v in both}
    else:
        both = set()
        combined, tie = pct[0], scores[0]
    ranked = sorted(combined, key=lambda v: (-combined[v], -tie[v], v))[:limit]
    rank_of = {v: k + 1 for k, v in enumerate(ranked)}
    channels = [{"node": v, **{k: prop.trace(v) for k, prop in zip("ab", found)}} for v in ranked]
    via = list(dict.fromkeys(u for c in channels for k in "ab" if k in c for u in c[k]
                             if u not in terminals and u not in rank_of))
    shown = list(dict.fromkeys([*a, *b, *ranked, *via]))
    got = await ex.nodes(kg, shown)
    degree_of = {v: d for prop in found for v, d in prop.degree.items()}
    nodes = []
    for v in shown:
        if v not in got:
            continue
        n = dict(got[v])
        if v in terminals:
            n["terminal"] = True
            n["side"] = "a" if v in a else "b"
        elif v not in rank_of:
            n["via"] = True
        else:
            n["rank"] = rank_of[v]
            n["score"] = round(combined[v], 4)
            n["a"], n["a_percentile"] = scores[0].get(v, 0.0), round(pct[0].get(v, 0.0), 4)
            if b:
                n["b"], n["b_percentile"] = scores[1].get(v, 0.0), round(pct[1].get(v, 0.0), 4)
        if v in degree_of:
            n["degree"] = degree_of[v]
        nodes.append(n)
    # Relationships: those of the channels' steps (a few per pair), then others among the nodes shown.
    steps = {(p[i], p[i + 1]) for c in channels for k in "ab" if k in c for p in [c[k]] for i in range(len(p) - 1)}
    edges: dict[str, dict[str, Any]] = {}

    def add(st: Step) -> None:
        e = _step_edge(ex, st)
        e["type"] = ex.type_name(info, e["predicate"])
        edges.setdefault(e["id"], e)

    for u, v in steps:
        for st in [st for o, st in srch.adj.get((kg, u), []) if o == v][:3]:
            add(st)
    on = set(shown)
    for u in shown:
        for o, st in srch.adj.get((kg, u), []):
            if len(edges) >= PROPAGATION_EDGES_SHOWN:
                break
            if o in on:
                add(st)
    stats = [{"rounds": p.rounds, "pushes": p.pushes, "relationships_read": p.edges_read,
              **({"stopped": p.stopped} if p.stopped else {})} for p in found]
    nid = lambda i: ex.node_id(kg, i)  # noqa: E731
    result: dict[str, Any] = {
        "kg": kg, "seeds": [nid(i) for i in a], "seeds_b": [nid(i) for i in b], "terminals": [nid(i) for i in [*a, *b]],
        "restart": restart, "epsilon": epsilon, "degree_normalized": degree_normalized,
        "ranked": [nid(i) for i in ranked],
        "channels": [{k: nid(v) if k == "node" else [nid(i) for i in v] for k, v in c.items()} for c in channels],
        "via": [nid(i) for i in via], "nodes": nodes, "edges": list(edges.values()),
        "reached": {"a": len(scores[0]), **({"b": len(scores[1]), "both": len(both)} if b else {})},
        "propagation": {"a": stats[0], **({"b": stats[1]} if b else {})},
        "label_colors": await ex.colors_for(nodes),
    }
    if srch.cut:
        result["hubs_cut"] = len(srch.cut)
    if avoided or avoid_types:
        result["avoided"] = {"nodes": [nid(i) for i in avoided], "types": list(avoid_types or [])}
    return result



# ------------------------------------------------------------------- nearest members of a set

async def members_of(ex: Explorer, kg: str, label: str, text: str) -> tuple[int, set[str] | None]:
    """How many nodes the set has, and its members' IRIs when they were listed (narrowed by
    `text`, or a small class); None when only the class tells membership."""
    info = await ex.info(kg)
    class_iri = info.class_iri.get(label)
    if class_iri is None:
        raise ExplorerError(f"Unknown label {label!r} in KG {kg}")
    if not text:
        return int(info.classes.get(class_iri, 0)), None
    found = await ex.autocomplete(kg, label, text, NEAREST_SET_MAX, look_up_shared=False)
    iris = {str(s["identifier"]) for s in found.get("suggestions", [])}
    return len(iris), iris


async def nearest_members(ex: Explorer, kg: str, source: str, label: str, text: str = "", max_hops: int = 4,
                          limit: int = 20, avoid_nodes: list[str] | None = None,
                          avoid_types: list[str] | None = None, follow_types: list[str] | None = None,
                          prune_hub_types: bool = True) -> dict[str, Any]:
    """The nodes of a set (class `label`, narrowed by `text`) nearest to the node `source`, with
    the shortest paths to them: a breadth-first search that stops at the first distance reaching
    the set (nearest.py). Within one KG.

    `follow_types` searches along a route (those predicates only) rather than in every direction;
    without one, a predicate that makes up most of a level is not searched through (reported in
    `types_skipped`), so that one kind of link cannot be a whole neighborhood. The members are
    ranked by degree-weighted path count, which tells the specific ones from those hanging off a
    well connected node."""
    info = await ex.info(kg)
    class_iri = info.class_iri.get(label)
    count, listed = await members_of(ex, kg, label, text)
    s, avoided = await _searcher(ex, kg, avoid_nodes, avoid_types, {source})
    rels: dict[str, Step] = {}  # the step each relationship id stands for
    follow = set(follow_types or [])
    skipped_types: dict[str, int] = {}  # predicates left out of the search, with what they held
    skip_types: set[str] = set()
    state: dict[str, Any] = {"read": 0, "rows": 0, "stopped": None}
    deadline = time.monotonic() + NEAREST_BUDGET

    def stop(why: str) -> None:
        state["stopped"] = state["stopped"] or why
        raise nearest.Stop(why)

    def tick() -> None:
        if time.monotonic() > deadline:
            stop(f"searched for {NEAREST_BUDGET:.0f} s")

    async def read(frontier: list[str]) -> list[str]:
        """Read the neighbors of as much of the frontier as the budgets allow, a batch at a time
        (KGF reads whole nodes, so a batch can be large); returns the nodes left unread."""
        todo = [i for i in frontier if (kg, i) not in s.adj]
        if not todo:
            return []
        if state["read"] >= NEAREST_MAX_READ:
            stop(f"read the neighbors of {state['read']:,} nodes")
        if state["rows"] >= NEAREST_MAX_ROWS:
            stop(f"read {state['rows']:,} relationships")
        batch = READ_CHUNK * READ_PARALLEL
        done = 0
        level_rows = 0
        while done < len(todo) and done < NEAREST_LEVEL_NODES:
            tick()
            if state["read"] >= NEAREST_MAX_READ or state["rows"] >= NEAREST_MAX_ROWS or level_rows >= NEAREST_LEVEL_ROWS:
                break
            chunk = todo[done:done + batch]
            await _read(s, kg, chunk)
            got = sum(len(s.adj.get((kg, i), ())) for i in chunk)
            state["read"] += len(chunk)
            state["rows"] += got
            level_rows += got
            done += len(chunk)
        return todo[done:]

    def walked(step: Step) -> bool:
        """Whether the search follows this step: along the route when one was given, and not
        through a predicate that floods the level."""
        p = step[2] if step[0] != "same_as" else SAME_AS
        return (not follow or p in follow) and p not in skip_types

    def hub_types(frontier: list[str]) -> None:
        """The predicates this level is made of (KGF read them with the nodes, so counting them
        costs nothing): one that holds most of the level is not searched through, and is
        reported. A level is cut by predicate only when one dominates it, never merely because
        it is large: leaving out a predicate blinds the search to a whole kind of path."""
        skip_types.clear()
        if not prune_hub_types:
            return
        hist: dict[str, int] = {}
        for i in frontier:
            for _, step in s.adj.get((kg, i), ()):
                p = step[2] if step[0] != "same_as" else SAME_AS
                if not follow or p in follow:
                    hist[p] = hist.get(p, 0) + 1
        total = sum(hist.values())
        if total < NEAREST_HUB_TYPE_MIN or len(hist) < 2:
            return
        for p, n in hist.items():
            if n >= NEAREST_HUB_TYPE_MIN and n > total * NEAREST_HUB_TYPE_SHARE and p not in follow:
                skip_types.add(p)
                skipped_types[p] = skipped_types.get(p, 0) + n

    def adjacency(frontier: list[str], keep: set[str] | None = None) -> nearest.Adjacency:
        adj: nearest.Adjacency = {}
        for i in frontier:
            for other, step in s.adj.get((kg, i), ()):
                if (keep is not None and other not in keep) or not walked(step):
                    continue
                rid = edge_id_of(step)
                rels[rid] = step
                adj.setdefault(i, []).append((other, rid))
        return adj

    def edge_id_of(step: Step) -> str:
        return "|".join(str(x) for x in step)

    async def neighbors(frontier: list[str]) -> tuple[nearest.Adjacency, set[str]]:
        left = await read(frontier)
        done = [i for i in frontier if i not in set(left)]
        hubs = {i for i in frontier if (kg, i) in s.cut} | set(left)
        hub_types(done)
        return adjacency(done), hubs

    async def member_neighbors(frontier: list[str]) -> nearest.Adjacency:
        """Members next to the frontier: its neighbors (cached for the full read) of the class."""
        left = await read(frontier)
        done = [i for i in frontier if i not in set(left)]
        skip_types.clear()  # the probe looks at members only: no predicate floods it
        others = list(dict.fromkeys(o for i in done for o, st in s.adj.get((kg, i), ()) if walked(st)))
        if not others:
            return {}
        if listed is not None:
            members = {o for o in others if o in listed}
        else:
            types, _ = await ex.types_of(kg, others)
            members = {o for o in others if class_iri in types.get(o, [])}
        return adjacency(done, members)

    seeds = sorted(listed) if listed is not None and len(listed) <= NEAREST_SET_MAX and listed else None
    if seeds:
        seeds = [i for i in seeds if i != source]
    found = await nearest.search(source, seeds, neighbors, member_neighbors, max_hops, NEAREST_MAX_ROWS) \
        if count else nearest.Search(source=source)
    found.stopped = found.stopped or state["stopped"]
    # The degrees are what was read with the nodes. The members are usually found without being
    # read themselves, so the few at the nearest distance are read for the ranking; where there
    # are many, their own degrees are left at one and the nodes leading to them decide.
    if found.distance and 0 < len(found.members) <= NEAREST_RANK_READ:
        try:
            await read(list(found.members))
        except (nearest.Stop, ExplorerError):
            pass
    degrees = {i: len(v) for (k, i), v in s.adj.items() if k == kg}
    picked = nearest.pick(found, limit, NEAREST_MAX_NODES, degrees=degrees, damping=NEAREST_DAMPING) \
        if found.distance else {"members": [], "counts": {}, "scores": {}, "nodes": [], "steps": [], "rels": {}}
    chosen = picked["members"]
    shown = [source, *chosen, *picked["nodes"]]
    info_nodes = await ex.nodes(kg, shown)
    nodes = [n for i in shown if (n := info_nodes.get(i))]
    for n in nodes:
        if n["identifier"] == source:
            n["terminal"], n["side"] = True, "a"
        elif n["identifier"] in chosen:
            n["terminal"], n["member"], n["paths"] = True, True, picked["counts"].get(n["identifier"], 0)
            if n["identifier"] in picked["scores"]:
                n["score"] = round(picked["scores"][n["identifier"]], 6)
    edges = list({e["id"]: e for rs in picked["rels"].values() for r in rs[:3]
                  for e in [_step_edge(ex, rels[r])]}.values())
    for n in nodes:
        n["id"] = ex.node_id(kg, n["identifier"])
    ids = {i: ex.node_id(kg, i) for i in shown}
    return {
        "kg": kg, "source": ids[source], "distance": found.distance,
        "members": {"label": label, **({"text": text} if text else {}), "kg": kg, "count": count,
                    "at_distance": len(found.members), "shown": len(chosen),
                    "ranked_by": "degree-weighted paths" if picked["scores"] else "shortest paths"},
        "terminals": [ids[source], *[ids[m] for m in chosen]],
        "groups": [[ids[source], *[ids[m] for m in chosen]]],
        "nodes": nodes, "edges": edges,
        "hubs_skipped": [], "hubs_skipped_count": len(found.hubs),
        "searched": {"relationships": state["rows"], "nodes": state["read"],
                     "levels": found.levels, "bidirectional": found.bidirectional, "max_hops": max_hops},
        **({"types_skipped": [{"type": t, "relationships": n} for t, n in sorted(skipped_types.items(), key=lambda kv: -kv[1])]}
           if skipped_types else {}),
        **({"followed": sorted(follow)} if follow else {}),
        **({"stopped": found.stopped} if found.stopped else {}),
        **({"avoided": {"nodes": avoided, "types": avoid_types or []}} if avoided or avoid_types else {}),
        "label_colors": await ex.colors_for(nodes),
    }
