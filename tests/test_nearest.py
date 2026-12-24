"""The nearest-members search (nearest.py) on small graphs, without a database."""

import pytest

from mcp_kgf_navigator import nearest

# s - a - k1        s - b - c - k3
# s - b - k2        (k1, k2: members at 2; k3 at 3)
# s - h (a hub) - k4
EDGES = [("s", "a"), ("a", "k1"), ("s", "b"), ("b", "k2"), ("b", "c"), ("c", "k3"), ("s", "h"), ("h", "k4"), ("a", "b")]
MEMBERS = {"k1", "k2", "k3", "k4"}


def graph(edges, hubs=()):
    adj = {}
    for k, (u, v) in enumerate(edges):
        adj.setdefault(u, []).append((v, f"r{k}"))
        adj.setdefault(v, []).append((u, f"r{k}"))

    async def neighbors(frontier):
        skip = {u for u in frontier if u in hubs}
        return {u: adj.get(u, []) for u in frontier if u not in skip}, skip

    async def member_neighbors(frontier):
        return {u: [(v, r) for v, r in adj.get(u, []) if v in MEMBERS] for u in frontier if u not in hubs}

    return neighbors, member_neighbors


@pytest.mark.parametrize("seeds", [None, sorted(MEMBERS)])
async def test_nearest_one_sided_and_bidirectional(seeds):
    neighbors, is_member = graph(EDGES, hubs={"h"})
    found = await nearest.search("s", seeds, neighbors, is_member, max_hops=4, max_rows=10_000)
    assert found.distance == 2
    assert sorted(found.members) == ["k1", "k2"]
    assert found.bidirectional is (seeds is not None)
    picked = nearest.pick(found, limit=10, max_nodes=10)
    assert sorted(picked["members"]) == ["k1", "k2"]
    assert sorted(picked["nodes"]) == ["a", "b"]
    assert set(picked["steps"]) == {("s", "a"), ("a", "k1"), ("s", "b"), ("b", "k2")}
    assert picked["counts"] == {"k1": 1, "k2": 1}
    assert all(picked["rels"][step] for step in picked["steps"])


async def test_nearest_counts_paths_and_limits():
    # Two shortest paths to m (via x and via y), one to n: m first; limit 1 keeps only m.
    edges = [("s", "x"), ("s", "y"), ("x", "m"), ("y", "m"), ("s", "z"), ("z", "n")]
    global MEMBERS
    saved, MEMBERS = MEMBERS, {"m", "n"}
    try:
        neighbors, is_member = graph(edges)
        found = await nearest.search("s", None, neighbors, is_member, max_hops=3, max_rows=1000)
        picked = nearest.pick(found, limit=1, max_nodes=10)
        assert picked["members"] == ["m"]
        assert picked["counts"]["m"] == 2 and picked["counts"]["n"] == 1
        assert sorted(picked["nodes"]) == ["x", "y"]  # both paths fit
        tight = nearest.pick(found, limit=1, max_nodes=1)
        assert len(tight["nodes"]) == 1  # the second path would exceed the room
    finally:
        MEMBERS = saved


async def test_nearest_hub_not_searched_through_and_max_hops():
    neighbors, is_member = graph([("s", "h"), ("h", "k4")], hubs={"h"})
    found = await nearest.search("s", None, neighbors, is_member, max_hops=4, max_rows=1000)
    assert found.distance is None and found.hubs == {"h"}
    neighbors, is_member = graph([("s", "a"), ("a", "c"), ("c", "k3")])
    assert (await nearest.search("s", None, neighbors, is_member, max_hops=2, max_rows=1000)).distance is None
    assert (await nearest.search("s", None, neighbors, is_member, max_hops=3, max_rows=1000)).distance == 3


async def test_nearest_bidirectional_long_path():
    # A chain of 5: the two searches meet in the middle; the path is complete.
    edges = [("s", "1"), ("1", "2"), ("2", "3"), ("3", "4"), ("4", "k1"), ("s", "x")]
    neighbors, is_member = graph(edges)
    found = await nearest.search("s", ["k1"], neighbors, is_member, max_hops=6, max_rows=1000)
    assert found.distance == 5 and found.members == ["k1"]
    picked = nearest.pick(found, limit=5, max_nodes=10)
    assert picked["nodes"] == ["1", "2", "3", "4"]
    assert len(picked["steps"]) == 5


async def test_nearest_source_in_set_and_empty_set():
    neighbors, is_member = graph(EDGES)
    found = await nearest.search("k1", ["k1"], neighbors, is_member, max_hops=4, max_rows=1000)
    assert found.distance is None  # the source itself is not its own nearest member
    found = await nearest.search("k1", None, neighbors, is_member, max_hops=4, max_rows=1000)
    assert found.distance == 3 and found.members == ["k2"]  # k1 - a - b - k2
