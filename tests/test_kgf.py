"""The KGF client, with a stand-in for the service's HTTP responses."""

import json

import httpx2 as httpx

from mcp_kgf_navigator.kgf import KGF


async def test_bind_repeated_from_the_cache():
    """More than one request of 1000 bindings: `binding` counts over all of them, and the rows are
    the same again when the responses come from the cache (which must not be changed)."""
    requests = []

    def answer(request: httpx.Request) -> httpx.Response:
        values = [row[0] for row in json.loads(request.content)["bindings"]["rows"]]
        requests.append(len(values))
        return httpx.Response(200, json={"rows": [
            {"binding": i, "o": {"type": "literal", "value": f"value of {v}"}} for i, v in enumerate(values)]})

    kgf = KGF("https://kgf.example", transport=httpx.MockTransport(answer))

    async def endpoint(ds: str, name: str) -> str:
        return f"https://kgf.example/{ds}/{name}"

    kgf.endpoint = endpoint  # type: ignore[method-assign]
    values = [f"<http://example.org/{i}>" for i in range(2500)]
    for _ in range(3):
        rows, _, complete = await kgf.bind("kg", ["?x", "?p", "?o"], "?x", values)
        assert complete and len(rows) == len(values)
        assert all(r["o"]["value"] == f"value of {values[r['binding']]}" for r in rows)
    assert sorted(requests) == [500, 1000, 1000]  # only the first time
    await kgf.close()
