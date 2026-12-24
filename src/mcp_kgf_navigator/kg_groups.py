"""The subject groups of the explorer's knowledge graph menu.

The KGF service has no categories, so they are kept here, by dataset id, in menu order. A dataset
not listed (a new one, or one of another service) is in `OTHER`, the last group; one listed that
the service does not have is ignored.
"""

from __future__ import annotations

OTHER = "Other"

KG_GROUPS: dict[str, tuple[str, ...]] = {
    "Biomedical": (
        "babel", "biomarkerkg", "digcfdekg", "evoweb", "gene-expression-atlas-okn", "glygenkg",
        "ncipidkg", "nde", "nestkg", "oard-kg", "pankgraph", "prokn", "rdkg", "spoke-genelab",
        "spoke-okn", "ubergraph",
    ),
    "Chemicals and toxicology": (
        "biobricks-aopwiki", "biobricks-ice", "biobricks-mesh", "biobricks-pubchem-annotations",
        "biobricks-tox21", "biobricks-toxcast", "fda-animal-health-kg", "fda-compliance-kg",
        "fda-drug-biologic-kg", "fda-food-cosmetic-kg", "fda-substance-kg", "fda-tobacco-kg",
        "medical-device-kg",
    ),
    "Environment and geography": (
        "climatemodelskg", "fiokg", "geoconnex", "hydrologykg", "kwg-environment", "kwg-hazards",
        "kwg-places", "kwg-society", "nasa-gesdisc-kg", "sawgraph", "sockg", "spatialkg", "ufokn",
        "wildlifekn",
    ),
    "Social": ("biohealth", "dreamkg", "nikg", "phaseskg", "ruralkg", "scales"),
    # Supply chains, identifier mappings and small knowledge bases; and all that are not listed.
    OTHER: ("bio101", "cognitive-kb", "identifier-mappings", "securechainkg", "sudokn"),
}

# KGs of ontology terms and identifier mappings, without data of their own: the explorer hides nodes
# that only they have until the user asks for them.
REFERENCE_KGS = frozenset({"babel", "identifier-mappings", "ubergraph", "wikidata"})

_GROUP_OF = {kg: group for group, kgs in KG_GROUPS.items() for kg in kgs}
_ORDER = {group: i for i, group in enumerate(KG_GROUPS)}


def group_of(kg: str) -> str:
    return _GROUP_OF.get(kg, OTHER)


def group_named(name: str) -> str | None:
    """The group of that name, in any case; None when there is none."""
    return next((g for g in KG_GROUPS if g.lower() == name.strip().lower()), None)


def by_group(kgs: list[str]) -> list[str]:
    """`kgs` with each group's together, in the order of the groups; within a group as given."""
    return sorted(kgs, key=lambda kg: _ORDER[group_of(kg)])
