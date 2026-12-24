"""Crosswalks: which classes of one KG are the same things as which classes of another (the Schema
Explorer's Crosswalks tab). They are read from data/crosswalks.json, which crosswalk_survey.py makes.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path
from typing import Any

from mcp_kgf_navigator.explorer import Explorer

DATA = Path(__file__).parent / "data" / "crosswalks.json"
METHODS = ("identifier", "link", "babel")  # in the order in which they are tried


@lru_cache(maxsize=1)
def load() -> dict[str, Any]:
    """{made: date, sample, classes, kgs: {kg: version}, crosswalks: [{method, via, a, b, links,
    estimated, examples}]}; a and b: {kg, label, nodes?, linked?}."""
    return json.loads(DATA.read_text(encoding="utf-8"))


async def crosswalks(ex: Explorer, kg: str | None = None) -> dict[str, Any]:
    """The crosswalks between the KGs in use: those of `kg`, each with examples, or without `kg`
    the pairs of KGs that have any: [{a, b, count, links, method: the first of METHODS they have}].
    `changed`: the KGs with another version than the one looked at; `missing`: those not looked at."""
    data, kgs, datasets = load(), list(await ex.kgs()), await ex.kgf.datasets()
    rows = [c for c in data["crosswalks"] if c["a"]["kg"] in kgs and c["b"]["kg"] in kgs]
    out: dict[str, Any] = {
        "kgs": kgs, "made": data["made"], "sample": data["sample"], "classes": data["classes"],
        "changed": [k for k in kgs if k in data["kgs"] and data["kgs"][k] != datasets[k].get("current")],
        "missing": [k for k in kgs if k not in data["kgs"]],
    }
    if kg:
        kg = await ex.check_kg(kg)
        return out | {"kg": kg, "crosswalks": [c for c in rows if kg in (c["a"]["kg"], c["b"]["kg"])]}
    pairs: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for c in rows:
        pairs[(c["a"]["kg"], c["b"]["kg"])].append(c)
    return out | {"pairs": sorted(({"a": a, "b": b, "count": len(cs), "links": sum(c["links"] for c in cs),
                                    "estimated": any(c["estimated"] for c in cs),
                                    "method": min((c["method"] for c in cs), key=METHODS.index)} for (a, b), cs in pairs.items()),
                                  key=lambda p: -p["links"])}


def crosswalks_text(found: dict[str, Any], top: int = 8) -> str:
    """For the model: the KGs that share the most nodes with `found["kg"]`."""
    links: Counter[str] = Counter()
    for c in found["crosswalks"]:
        links[next(x["kg"] for x in (c["a"], c["b"]) if x["kg"] != found["kg"])] += c["links"]
    if not links:
        return ""
    return (f" It has nodes in common with {len(links)} other KGs (Crosswalks tab; estimates), most with: "
            + ", ".join(k for k, _ in links.most_common(top)) + ".")
