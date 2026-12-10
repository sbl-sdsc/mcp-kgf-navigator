"""Settings from the environment (or a .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_URL = "https://apps.okn.us/kgf"
DEFAULT_ONTOLOGY_LOOKUP = "https://www.ebi.ac.uk/ols4/api/terms"
DEFAULT_WIKIDATA_LOOKUP = "https://www.wikidata.org/w/api.php"


def _bool(value: str | None, default: bool) -> bool:
    if value is None or not value.strip():
        return default
    return value.strip().lower() not in ("0", "off", "false", "no", "none")


def _list(value: str | None) -> list[str]:
    if not value or value.strip().lower() in ("", "all", "*"):
        return []
    return [v.strip() for v in value.split(",") if v.strip()]


@dataclass
class Settings:
    url: str = DEFAULT_URL
    # Datasets (KGs) to use, by id; empty: every dataset the service lists.
    datasets: list[str] = field(default_factory=list)
    timeout: float = 30.0
    concurrency: int = 16  # requests to the service at a time
    menu_classes: int = 40  # classes per KG in the explorer's menu (the largest)
    same_as: bool = True  # look up a node's IRI in the other KGs (SAME_AS links)
    # KGs to read definitions (and names) from when a node's own KG has none, in order.
    definition_kgs: list[str] = field(default_factory=lambda: ["ubergraph"])
    # The KG whose skos:exactMatch cliques say which identifiers name the same thing (merging
    # equivalent identifiers); empty: none.
    equivalence_kg: str = "babel"
    # A service that names ontology classes no KG names (SIO_010043 -> protein): the EBI Ontology
    # Lookup Service's terms endpoint, asked with ?iri=; empty: none.
    ontology_lookup: str = DEFAULT_ONTOLOGY_LOOKUP
    # Wikidata's API, for predicates that are Wikidata properties (P403 -> mouth of the
    # watercourse); empty: none.
    wikidata_lookup: str = DEFAULT_WIKIDATA_LOOKUP
    instructions: str = ""

    @classmethod
    def from_env(cls) -> Settings:
        e = os.environ
        return cls(
            url=(e.get("KGF_URL") or DEFAULT_URL).rstrip("/"),
            datasets=_list(e.get("KGF_DATASETS")),
            timeout=float(e.get("KGF_TIMEOUT") or 30),
            concurrency=max(1, int(e.get("KGF_CONCURRENCY") or 16)),
            menu_classes=max(1, int(e.get("KGF_MENU_CLASSES") or 40)),
            same_as=_bool(e.get("KGF_SAME_AS"), True),
            definition_kgs=_list(e.get("KGF_DEFINITION_KGS")) if e.get("KGF_DEFINITION_KGS") is not None else ["ubergraph"],
            equivalence_kg=(e.get("KGF_EQUIVALENCE_KG") if e.get("KGF_EQUIVALENCE_KG") is not None else "babel").strip(),
            ontology_lookup=(e.get("KGF_ONTOLOGY_LOOKUP") if e.get("KGF_ONTOLOGY_LOOKUP") is not None
                             else DEFAULT_ONTOLOGY_LOOKUP).strip(),
            wikidata_lookup=(e.get("KGF_WIKIDATA_LOOKUP") if e.get("KGF_WIKIDATA_LOOKUP") is not None
                             else DEFAULT_WIKIDATA_LOOKUP).strip(),
            instructions=(e.get("INSTRUCTIONS") or "").strip(),
        )


def load_env_file(path: str | None = None) -> Path | None:
    """Read KEY=VALUE lines from `path`, $ENV_FILE or ./.env; variables already set win."""
    candidate = Path(path or os.environ.get("ENV_FILE") or ".env").expanduser()
    if not candidate.is_file():
        return None
    for line in candidate.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip().removeprefix("export ").strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        os.environ.setdefault(key, value)
    return candidate
