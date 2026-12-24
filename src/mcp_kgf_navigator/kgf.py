"""Async client for the Knowledge Graph Fragments (KGF) HTTP API (https://apps.okn.us/kgf).

KGF serves each dataset (a knowledge graph) as triple-pattern fragments, with counts, distinct
values, full-text search over labels, labels for IRIs, a schema summary, and bind joins (one
triple pattern evaluated for up to 1000 bindings of a variable in one request).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections import OrderedDict
from typing import Any
from urllib.parse import urlsplit

import httpx2 as httpx

from mcp_kgf_navigator.terms import bracket

log = logging.getLogger("mcp_kgf_navigator.kgf")

MAX_BINDINGS = 1000  # per bind-join request (the service's max_bindings)
MAX_LIMIT = 10000  # rows per page (max_limit)
CATALOG_TTL = 600.0
CACHE_TTL = 600.0
CACHE_SIZE = 4000


class KGFError(Exception):
    """The KGF service refused or failed a request."""

    def __init__(self, message: str, status: int | None = None, code: str | None = None):
        super().__init__(message)
        self.status = status
        self.code = code


class _TTLCache:
    def __init__(self, size: int = CACHE_SIZE, ttl: float = CACHE_TTL):
        self.size, self.ttl = size, ttl
        self.data: OrderedDict[str, tuple[float, Any]] = OrderedDict()

    def get(self, key: str) -> Any:
        hit = self.data.get(key)
        if hit is None:
            return None
        when, value = hit
        if time.monotonic() - when > self.ttl:
            self.data.pop(key, None)
            return None
        self.data.move_to_end(key)
        return value

    def put(self, key: str, value: Any) -> None:
        self.data[key] = (time.monotonic(), value)
        self.data.move_to_end(key)
        while len(self.data) > self.size:
            self.data.popitem(last=False)


class KGF:
    def __init__(self, url: str, timeout: float = 30.0, concurrency: int = 16,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.url = url.rstrip("/")
        parts = urlsplit(self.url)
        self.origin = f"{parts.scheme}://{parts.netloc}"
        self.client = httpx.AsyncClient(
            timeout=timeout, transport=transport,
            headers={"Accept": "application/json", "User-Agent": "mcp-kgf-navigator"},
            limits=httpx.Limits(max_connections=concurrency * 2, max_keepalive_connections=concurrency),
        )
        self.sem = asyncio.Semaphore(concurrency)
        self.cache = _TTLCache()
        self._catalog: tuple[float, dict[str, Any]] | None = None
        self._catalog_lock = asyncio.Lock()

    async def close(self) -> None:
        await self.client.aclose()

    # ------------------------------------------------------------------ transport

    async def _request(self, method: str, url: str, params: dict[str, Any] | None = None,
                       body: dict[str, Any] | None = None) -> Any:
        params = {k: v for k, v in (params or {}).items() if v is not None}
        for k, v in params.items():
            if isinstance(v, bool):
                params[k] = "true" if v else "false"
        async with self.sem:
            try:
                if method == "GET":
                    resp = await self.client.get(url, params=params)
                else:
                    resp = await self.client.post(url, params=params, json=body,
                                                  headers={"Content-Type": "application/json"})
            except httpx.TimeoutException as e:
                raise KGFError(f"KGF request timed out: {url}") from e
            except httpx.HTTPError as e:
                raise KGFError(f"KGF service not reachable ({type(e).__name__}): {e}") from e
        if resp.status_code >= 400:
            try:
                problem = resp.json()
                detail = problem.get("detail") or problem.get("title") or resp.text
                code = problem.get("code")
            except (ValueError, json.JSONDecodeError):
                detail, code = resp.text[:300], None
            raise KGFError(f"KGF {resp.status_code}: {detail}", resp.status_code, code)
        ctype = resp.headers.get("content-type", "")
        if "json" in ctype:
            return resp.json()
        return resp.text

    async def _get(self, url: str, params: dict[str, Any] | None = None, cache: bool = True) -> Any:
        key = "GET " + url + "?" + json.dumps(params or {}, sort_keys=True)
        if cache and (hit := self.cache.get(key)) is not None:
            return hit
        value = await self._request("GET", url, params)
        if cache:
            self.cache.put(key, value)
        return value

    async def _post(self, url: str, body: dict[str, Any], cache: bool = True) -> Any:
        key = "POST " + url + " " + json.dumps(body, sort_keys=True)
        if cache and (hit := self.cache.get(key)) is not None:
            return hit
        value = await self._request("POST", url, body=body)
        if cache:
            self.cache.put(key, value)
        return value

    # ------------------------------------------------------------------ catalog

    async def catalog(self) -> dict[str, Any]:
        """The service's dataset list ({datasets, caps, budgets, implementation}), cached."""
        async with self._catalog_lock:
            if self._catalog and time.monotonic() - self._catalog[0] < CATALOG_TTL:
                return self._catalog[1]
            data = await self._request("GET", self.url)
            if not isinstance(data, dict) or "datasets" not in data:
                raise KGFError(f"{self.url} did not return a KGF dataset list")
            self._catalog = (time.monotonic(), data)
            return data

    async def datasets(self) -> dict[str, dict[str, Any]]:
        return {d["id"]: d for d in (await self.catalog())["datasets"]}

    async def endpoint(self, ds: str, name: str) -> str:
        """The absolute URL of dataset `ds`'s endpoint `name` (fragment, count, search, ...),
        for its current version."""
        datasets = await self.datasets()
        if ds not in datasets:
            raise KGFError(f"Unknown KG {ds!r}")
        links = datasets[ds].get("links") or {}
        path = links.get(name)
        if not path:
            base = links.get("manifest", f"/kgf/{ds}/v/{datasets[ds]['current']}/manifest").rsplit("/", 1)[0]
            path = f"{base}/{name}"
        return self.origin + path if path.startswith("/") else path

    # ------------------------------------------------------------------ endpoints

    async def fragment(self, ds: str, s: str | None = None, p: str | None = None, o: str | None = None,
                       limit: int = 100, cursor: str | None = None, labels: bool = False,
                       o_text: str | None = None) -> dict[str, Any]:
        """Triples matching a pattern; s/p/o in KGF syntax (`<iri>`, `"literal"`, `_:b`), None for any.
        Returns {rows: [{s?, p?, o?}], cardinality, labels?, next}; only unbound positions are in rows."""
        return await self._get(await self.endpoint(ds, "fragment"), {
            "s": s, "p": p, "o": o, "o.text": o_text, "limit": min(limit, MAX_LIMIT), "cursor": cursor,
            "labels": True if labels else None,
        })

    async def fragment_all(self, ds: str, s: str | None = None, p: str | None = None, o: str | None = None,
                           max_rows: int = 1000, labels: bool = False) -> tuple[list[dict[str, Any]], dict[str, Any], int]:
        """All rows of a fragment, following cursors up to `max_rows`. Returns (rows, labels, cardinality)."""
        rows: list[dict[str, Any]] = []
        names: dict[str, Any] = {}
        cursor = None
        card = 0
        while True:
            page = await self.fragment(ds, s, p, o, limit=min(MAX_LIMIT, max_rows - len(rows)), cursor=cursor, labels=labels)
            rows += page.get("rows", [])
            names.update(page.get("labels") or {})
            card = (page.get("cardinality") or {}).get("value", len(rows))
            cursor = page.get("next")
            if not cursor or len(rows) >= max_rows:
                return rows, names, card

    async def bind(self, ds: str, pattern: list[str], var: str, values: list[str], labels: bool = False,
                   max_rows: int = 20000, page: int = MAX_LIMIT, cache: bool = True) -> tuple[list[dict[str, Any]], dict[str, Any], bool]:
        """Bind join: the triple `pattern` ([s, p, o], variables as `?x`) for each of `values`
        (KGF terms) bound to variable `var`, in requests of up to 1000 bindings. Returns (rows,
        labels, complete); each row has `binding` (index into `values`) and the pattern's variables
        by position name (s, p, o). Stops after `max_rows` rows (complete is then False)."""
        rows: list[dict[str, Any]] = []
        names: dict[str, Any] = {}
        complete = True
        url = await self.endpoint(ds, "fragment")
        chunks = [values[i:i + MAX_BINDINGS] for i in range(0, len(values), MAX_BINDINGS)]

        async def run(offset: int, chunk: list[str]) -> tuple[list[dict[str, Any]], dict[str, Any], bool]:
            out: list[dict[str, Any]] = []
            labs: dict[str, Any] = {}
            cursor = None
            budget = max(page, max_rows // max(1, len(chunks)))
            while True:
                body: dict[str, Any] = {"pattern": pattern, "bindings": {"vars": [var], "rows": [[v] for v in chunk]},
                                        "limit": min(page, budget - len(out))}
                if labels:
                    body["labels"] = True
                if cursor:
                    body["cursor"] = cursor
                data = await self._post(url, body, cache)
                # Copies: the response is in the cache, and is used again.
                out += [{**r, "binding": r.get("binding", 0) + offset} for r in data.get("rows", [])]
                labs.update(data.get("labels") or {})
                cursor = data.get("next")
                if not cursor:
                    return out, labs, True
                if len(out) >= budget:
                    return out, labs, False

        parts = await asyncio.gather(*(run(i * MAX_BINDINGS, c) for i, c in enumerate(chunks)))
        for out, labs, done in parts:
            rows += out
            names.update(labs)
            complete = complete and done
        return rows, names, complete

    async def count(self, ds: str, s: str | None = None, p: str | None = None, o: str | None = None) -> int:
        data = await self._get(await self.endpoint(ds, "count"), {"s": s, "p": p, "o": o})
        return int((data.get("count") or {}).get("value", 0))

    async def count_each(self, ds: str, role: str, iris: list[str], predicate: str | None = None,
                         cache: bool = True) -> list[int]:
        """Per IRI, how many triples (with `predicate`, else any) have it as `role` (s or o): one
        request per 1000 IRIs (the count endpoint with bindings)."""
        url = await self.endpoint(ds, "count")
        p = bracket(predicate) if predicate else "?p"
        pattern = ["?x", p, "?o"] if role == "s" else ["?s", p, "?x"]
        out = [0] * len(iris)
        for start in range(0, len(iris), MAX_BINDINGS):
            chunk = iris[start:start + MAX_BINDINGS]
            data = await self._post(url, {"pattern": pattern,
                                          "bindings": {"vars": ["?x"], "rows": [[bracket(i)] for i in chunk]}}, cache)
            for c in data.get("counts", []):
                out[start + int(c.get("binding", 0))] = int((c.get("count") or {}).get("value", 0))
        return out

    async def sample(self, ds: str, n: int, s: str | None = None, p: str | None = None, o: str | None = None) -> list[dict[str, Any]]:
        """Up to `n` (at most 1000) of the triples matching a pattern, at random (the same ones each
        time); rows have the positions that are not given."""
        return (await self._get(await self.endpoint(ds, "sample"), {"s": s, "p": p, "o": o, "n": n}, cache=False)).get("rows", [])

    async def namespaces(self, ds: str) -> tuple[list[str], bool]:
        """The known namespaces in which `ds` has entities, and whether it has some in others."""
        got = (await self._get(await self.endpoint(ds, "summary"), {"format": "json"})).get("namespaces") or {}
        roles = got.get("roles") or {}
        return ([x["namespace"] for x in got.get("namespaces", []) if x.get("subject") or x.get("object")],
                any((roles.get(r) or {}).get("residual", 1) for r in ("subject", "object")))

    async def prefixes(self, ds: str) -> dict[str, str]:
        """The service's table of known namespaces, {prefix: namespace} (the same for every dataset)."""
        return (await self._get(await self.endpoint(ds, "manifest"))).get("prefixes") or {}

    async def homepage(self, ds: str) -> str:
        """The web page the dataset's manifest names (`homepage`), when it is an http(s) address."""
        url = str((await self._get(await self.endpoint(ds, "manifest"))).get("homepage") or "").strip()
        return url if re.match(r"^https?://[^\s/]+", url, re.IGNORECASE) else ""

    async def distinct(self, ds: str, group_by: str, s: str | None = None, p: str | None = None,
                       o: str | None = None, limit: int = 1000, labels: bool = False) -> dict[str, Any]:
        """Distinct values of one position (s, p or o) among the triples matching the others, with
        counts: {rows: [{<group_by>: term, count}], distinct, cardinality}."""
        return await self._get(await self.endpoint(ds, "distinct"), {
            "group_by": group_by, "s": s, "p": p, "o": o, "limit": limit, "labels": True if labels else None,
        })

    async def search(self, ds: str, q: str, limit: int = 20, predicate: str | None = None) -> dict[str, Any]:
        """Full-text search over labels: {results: [{subject, label, match, match_kind, score}]}."""
        return await self._get(await self.endpoint(ds, "search"), {"q": q, "limit": limit, "predicate": predicate})

    async def terms(self, ds: str, prefix: str, role: str = "object", limit: int = 50) -> list[dict[str, Any]]:
        """Terms that start with `prefix` (KGF syntax: a literal prefix starts with `"`; case
        matters), as JSON terms."""
        data = await self._get(await self.endpoint(ds, "terms"), {"prefix": prefix, "role": role, "limit": limit})
        return [t["term"] for t in data.get("terms", []) if t.get("term")]

    async def labels(self, ds: str, iris: list[str]) -> dict[str, str]:
        """Labels of IRIs (those without one are left out)."""
        out: dict[str, str] = {}
        url = await self.endpoint(ds, "labels")
        todo = [i for i in dict.fromkeys(iris) if not i.startswith("_:")]
        for start in range(0, len(todo), 1000):
            chunk = todo[start:start + 1000]
            data = await self._post(url, {"iris": [bracket(i) for i in chunk]})
            for entry in data.get("labels", []):
                if entry.get("label"):
                    out[entry["iri"]["value"]] = entry["label"]
        return out

    async def label_values(self, ds: str, iris: list[str], predicates: list[str]) -> dict[str, tuple[str, str]]:
        """Per IRI, its value for the first of `predicates` (in that order) it has, and that
        predicate: the labels endpoint with other predicates than the label ones (definitions,
        descriptions). IRIs with none are left out."""
        out: dict[str, tuple[str, str]] = {}
        url = await self.endpoint(ds, "labels")
        todo = [i for i in dict.fromkeys(iris) if not i.startswith("_:")]
        for start in range(0, len(todo), 1000):
            chunk = todo[start:start + 1000]
            data = await self._post(url, {"iris": [bracket(i) for i in chunk], "labels": [bracket(p) for p in predicates],
                                          "label_source": True})
            for entry in data.get("labels", []):
                if entry.get("label"):
                    out[entry["iri"]["value"]] = (entry["label"], (entry.get("label_source") or {}).get("predicate", ""))
        return out

    async def schema(self, ds: str, **params: Any) -> dict[str, Any]:
        return await self._get(await self.endpoint(ds, "schema"), {"view": "design", **params})

    async def schema_all(self, ds: str, max_items: int = 5000, **params: Any) -> list[dict[str, Any]]:
        """All items of a schema listing (following cursors up to `max_items`)."""
        items: list[dict[str, Any]] = []
        cursor = None
        while True:
            data = await self.schema(ds, limit=1000, cursor=cursor, **params)
            items += data.get("items", [])
            cursor = data.get("next")
            if not cursor or len(items) >= max_items:
                return items

    async def summary(self, ds: str) -> str:
        data = await self._get(await self.endpoint(ds, "summary"))
        return data if isinstance(data, str) else json.dumps(data)

    async def describe(self, ds: str, iri: str, direction: str = "both", limit: int = 100,
                       labels: bool = False) -> dict[str, Any]:
        return await self._get(await self.endpoint(ds, "describe"), {
            "iri": bracket(iri), "direction": direction, "limit": limit, "labels": True if labels else None,
        })
