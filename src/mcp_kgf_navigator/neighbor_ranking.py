"""Which neighbors are shown when a relationship type has more than fit: the best first, by a
number on the relationships (as in mcp-neo4j-explorer). Which one is read from the data: its name
says what it measures (general terms of scores and statistics, not of any KG), and the node's own
relationships that they have it."""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

COVERAGE = 0.5  # a number ranks on its own accord only if at least this part of the relationships has it
OPTIONS = 12  # properties offered to rank by
_SCORE_WORDS = {"score", "scores", "confidence", "probability", "likelihood", "llr", "weight", "similarity", "strength",
                "relevance", "rating"}
_P_WORDS = {"pval", "pvalue", "padj", "adjp", "qval", "qvalue", "fdr", "evalue"}
_COUNT_WORDS = {"count", "counts", "number", "num", "n"}
_EVIDENCE_WORDS = {"evidence", "evidences", "publication", "publications", "pmid", "pmids", "paper", "papers", "citation",
                   "citations", "reference", "references", "assertion", "assertions", "support", "study", "studies"}
_ERROR_WORDS = {"se", "sem", "stderr", "sd", "std", "stdev", "variance"}  # how sure a number is, not the number
_ID_WORDS = {"id", "ids", "identifier"}


def _words(prop: str) -> list[str]:
    return [w.lower() for w in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+", prop.rsplit(":", 1)[-1])]


def rank_kind(prop: str) -> tuple[int | None, str]:
    """How a number named `prop` (a CURIE or local name) ranks relationships: its preference (0 a
    score or confidence, 1 a p-value, 2 an effect size, 3 a count of evidence, None: only when
    asked for) and which values come first (`highest`, `lowest`, or `largest`: in absolute value)."""
    words = _words(prop)
    have, joined = set(words), "".join(words)
    if have & _ERROR_WORDS:
        return None, "lowest"
    if have & _P_WORDS or words[-1:] == ["p"] or any(a in ("p", "q", "e") and b in ("val", "value", "adj") for a, b in zip(words, words[1:])):
        return 1, "highest" if any(w.endswith("log") for w in words) else "lowest"  # -log10(p)
    if any(x in joined for x in ("logfc", "lnfc", "foldchange", "logratio", "effectsize")) or have & {"correlation", "corr"}:
        return 2, "largest"
    if have & _SCORE_WORDS:
        return 0, "highest"
    if have & _COUNT_WORDS and have & _EVIDENCE_WORDS:
        return 3, "highest"
    return None, "lowest" if have & {"rank", "distance"} else "highest"


@dataclass(frozen=True)
class Ranking:
    """How the neighbors of one relationship type and direction are ranked."""

    by: str | None = None  # the property; None: nothing fit to rank by (then the service's order)
    ties: str | None = None  # the property that orders equal values of `by`
    options: tuple[str, ...] = ()  # properties that could be used, the likely ones first

    def fields(self) -> dict[str, Any]:
        """What the type's entry in `relationships` says of it."""
        return {**({"ranked_by": self.by, "rank_order": rank_kind(self.by)[1]} if self.by else {}),
                **({"rank_options": list(self.options)} if self.options else {})}


def rank_choice(found: Iterable[tuple[str, int, int]], n: int, wanted: str | None = None) -> Ranking:
    """The ranking for `n` relationships with the numeric properties `found`, as (name,
    relationships that have it, distinct values); `wanted` is the property asked for. Equal values
    (many p-values are 0) are ordered by a number of another kind, such as the effect size."""
    usable = [(rank_kind(p)[0], -have, len(p), p) for p, have, distinct in found
              if have and distinct > 1 and not set(_words(p)) & _ID_WORDS]
    usable.sort(key=lambda u: (u[0] is None, u[0] or 0, *u[1:]))
    fit = [(tier, p) for tier, have, _, p in usable if tier is not None and -have >= COVERAGE * n]
    by = wanted if wanted in [u[3] for u in usable] else fit[0][1] if fit else None
    ties = next((p for tier, p in fit if tier != rank_kind(by)[0]), None) if by else None
    return Ranking(by, ties, tuple(dict.fromkeys([u[3] for u in usable][:OPTIONS] + ([by] if by else []))))


def is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and not math.isnan(v)


def sort_key(prop: str, values: Iterable[float] | None) -> float:
    """Sorts a relationship by its `values` of `prop`, the best first (of several, its best counts;
    one without a value comes last)."""
    order = rank_kind(prop)[1]
    keys = [v if order == "lowest" else -abs(v) if order == "largest" else -v for v in values or ()]
    return min(keys, default=math.inf)
