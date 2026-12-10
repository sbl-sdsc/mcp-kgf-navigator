"""Graph filters: the explorer's small, forgiving expression language, evaluated in Python over
RDF data (the KGF service has no server-side filtering beyond triple patterns).

Examples::

    label = Disease
    not type = biolink:subclass_of
    name contains kinase
    node.value > 40                  (a literal property of the neighbor)
    year >= 2020 and source = PLACES
    description                      (the property exists)

Grammar (case-insensitive keywords)::

    expr    := and ("or" | "||") and ...
    and     := not ("and" | "&&" | ",") not ...
    not     := "not" not | "(" expr ")" | test
    test    := operand [op value | ("contains" | "starts with" | "ends with") value]
    operand := name | "abs" "(" name ")" | "|" name "|"
    name    := word | `quoted name`, optionally prefixed by edge./r./rel. or node./n.
    op      := > >= < <= = == != <> ≥ ≤ ≠ | greater than | more than | above | over
               | less than | below | under | at least | at most | is | is not | equals
    value   := number | "string" | 'string' | true | false | bare word

In RDF a relationship (a triple) has no properties of its own, so a property is the neighbor's
literal value for a predicate, named by the predicate's local name or CURIE (`value`,
`rdfs:label`). `label` is the neighbor's class, `type` the predicate, `name` its label and
`identifier` its IRI (or CURIE). A comparison only applies to neighbors whose class has the
property (from the KG's schema); others pass it, also under `not`. Text comparisons ignore case;
values that look like numbers compare as numbers.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from typing import Any, Callable

MAX_FILTER_LENGTH = 1000  # a node's own filter is combined with the one above the graph

EDGE_PREFIXES = ("edge", "r", "rel", "relationship")
NODE_PREFIXES = ("node", "n", "neighbor", "neighbour")
FILLER = {
    "only", "show", "me", "just", "keep", "all", "filter", "filtered", "by", "for",
    "edges", "edge", "relationships", "relationship", "rels", "neighbors", "neighbours", "nodes",
    "with", "where", "having", "that", "which", "have", "has", "an", "a", "the",
}
SYMBOL_OPS = {">": ">", ">=": ">=", "<": "<", "<=": "<=", "=": "=", "==": "=", "!=": "!=",
              "<>": "!=", "≥": ">=", "≤": "<=", "≠": "!="}
WORD_OPS = [  # longest phrases first
    (("is", "not"), "!="), (("greater", "than"), ">"), (("more", "than"), ">"),
    (("less", "than"), "<"), (("fewer", "than"), "<"), (("at", "least"), ">="),
    (("at", "most"), "<="), (("above",), ">"), (("over",), ">"), (("below",), "<"),
    (("under",), "<"), (("equals",), "="), (("is",), "="), (("contains",), "contains"),
    (("starts", "with"), "starts with"), (("startswith",), "starts with"), (("begins", "with"), "starts with"),
    (("ends", "with"), "ends with"), (("endswith",), "ends with"),
]

_TOKEN = re.compile(
    r"""\s*(?:
      (?P<num>[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)(?![\w.])
    | (?P<str>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')
    | (?P<quoted>`(?:[^`]|``)+`)
    | (?P<op>>=|<=|!=|<>|==|&&|\|\||[=<>≥≤≠(),|])
    | (?P<word>[^\W\d](?:[\w.\-]|:(?=\w))*)
    )""",
    re.X,
)


class FilterError(ValueError):
    """The filter text cannot be parsed or names an unknown property."""


@dataclass(frozen=True)
class Tok:
    kind: str  # num, str, quoted, op, word
    text: str
    pos: int


def tokenize(text: str) -> list[Tok]:
    tokens, i = [], 0
    while i < len(text):
        if text[i:].strip() == "":
            break
        m = _TOKEN.match(text, i)
        if not m or m.end() == i:
            j = i + len(text[i:]) - len(text[i:].lstrip())
            raise FilterError(f"Unexpected {text[j]!r} at position {j + 1}")
        kind = m.lastgroup
        tokens.append(Tok(kind, m.group(kind), m.start(kind)))
        i = m.end()
    return tokens


# AST: ("or", a, b) | ("and", a, b) | ("not", a) | ("test", operand, op | None, value)
# operand: ("prop", scope | None, name) | ("abs", operand) | ("label",) | ("type",)


class _Parser:
    def __init__(self, tokens: list[Tok]):
        self.toks = tokens
        self.i = 0

    def peek(self, k: int = 0) -> Tok | None:
        return self.toks[self.i + k] if self.i + k < len(self.toks) else None

    def word(self, k: int = 0) -> str | None:
        t = self.peek(k)
        return t.text.lower() if t and t.kind == "word" else None

    def take(self) -> Tok:
        t = self.peek()
        if t is None:
            raise FilterError("Unexpected end of filter")
        self.i += 1
        return t

    def expect_op(self, text: str) -> None:
        t = self.take()
        if t.kind != "op" or t.text != text:
            raise FilterError(f"Expected {text!r} at position {t.pos + 1}, found {t.text!r}")

    def parse(self) -> tuple:
        self.skip_filler()
        if self.peek() is None:
            raise FilterError("Empty filter")
        node = self.parse_or()
        if (t := self.peek()) is not None:
            raise FilterError(f"Unexpected {t.text!r} at position {t.pos + 1}")
        return node

    def skip_filler(self) -> None:
        # Drop leading filler words, unless one is itself compared ("edges > 2").
        while self.word() in FILLER and not self.at_op(1):
            self.i += 1

    def at_op(self, k: int = 0) -> bool:
        """Whether a comparison operator (symbol or word phrase) starts at token k."""
        t = self.peek(k)
        if t is None:
            return False
        if t.kind == "op" and t.text in SYMBOL_OPS:
            return True
        return any(all(self.word(k + j) == w for j, w in enumerate(phrase)) for phrase, _ in WORD_OPS)

    def parse_or(self) -> tuple:
        node = self.parse_and()
        while self.word() == "or" or self.is_op("||"):
            self.i += 1
            self.skip_filler()
            node = ("or", node, self.parse_and())
        return node

    def parse_and(self) -> tuple:
        node = self.parse_not()
        while self.word() == "and" or self.is_op("&&") or self.is_op(","):
            self.i += 1
            self.skip_filler()
            node = ("and", node, self.parse_not())
        return node

    def is_op(self, text: str) -> bool:
        t = self.peek()
        return t is not None and t.kind == "op" and t.text == text

    def parse_not(self) -> tuple:
        if self.word() == "not":
            self.i += 1
            return ("not", self.parse_not())
        if self.is_op("("):
            self.i += 1
            node = self.parse_or()
            self.expect_op(")")
            return node
        return self.parse_test()

    def parse_test(self) -> tuple:
        operand = self.parse_operand()
        op = self.parse_comparison()
        if op is None:
            return ("test", operand, None, None)
        return ("test", operand, op, self.parse_value())

    def parse_operand(self) -> tuple:
        if self.word() == "abs" and self.is_op_at(1, "("):
            self.i += 2
            inner = self.parse_operand()
            self.expect_op(")")
            return ("abs", inner)
        if self.is_op("|"):
            self.i += 1
            inner = self.parse_operand()
            self.expect_op("|")
            return ("abs", inner)
        t = self.take()
        if t.kind == "quoted":
            return ("prop", None, t.text[1:-1].replace("``", "`"))
        if t.kind != "word":
            raise FilterError(f"Expected a property name at position {t.pos + 1}, found {t.text!r}")
        text = t.text
        lower = text.lower()
        if lower == "label":
            return ("label",)
        if lower == "type":
            return ("type",)
        if "." in text:
            prefix, rest = text.split(".", 1)
            if prefix.lower() in EDGE_PREFIXES and rest:
                return ("prop", "edge", rest)
            if prefix.lower() in NODE_PREFIXES and rest:
                return ("prop", "node", rest)
        return ("prop", None, text)

    def is_op_at(self, k: int, text: str) -> bool:
        t = self.peek(k)
        return t is not None and t.kind == "op" and t.text == text

    def parse_comparison(self) -> str | None:
        # "is above 2", "is greater than 2": the "is" adds nothing ("is not" is its own phrase).
        if self.word() == "is" and self.word(1) != "not" and self.at_op(1):
            self.i += 1
        t = self.peek()
        if t is None:
            return None
        if t.kind == "op" and t.text in SYMBOL_OPS:
            self.i += 1
            return SYMBOL_OPS[t.text]
        for phrase, op in WORD_OPS:
            if all(self.word(j) == w for j, w in enumerate(phrase)):
                self.i += len(phrase)
                return op
        return None

    def parse_value(self) -> Any:
        t = self.take()
        if t.kind == "num":
            v = float(t.text)
            return int(v) if v.is_integer() and re.fullmatch(r"[-+]?\d+", t.text) else v
        if t.kind == "str":
            return re.sub(r"\\(.)", r"\1", t.text[1:-1])
        if t.kind == "quoted":
            return t.text[1:-1].replace("``", "`")
        if t.kind == "word":
            # A bare value runs until and/or/a comma/a parenthesis: name contains heat shock
            words = [t.text]
            while (n := self.peek()) is not None and n.kind in ("word", "num") and self.word() not in ("and", "or"):
                words.append(self.take().text)
            text = " ".join(words)
            return {"true": True, "false": False}.get(text.lower(), text)
        raise FilterError(f"Expected a value at position {t.pos + 1}, found {t.text!r}")


def parse_filter(text: str) -> tuple:
    if len(text) > MAX_FILTER_LENGTH:
        raise FilterError(f"Filter is longer than {MAX_FILTER_LENGTH} characters")
    return _Parser(tokenize(text)).parse()


# --------------------------------------------------------------------------- evaluation

NAME_PROPS = {"name", "symbol", "title"}
ID_PROPS = {"identifier", "iri", "id", "uri", "curie"}


@dataclass
class Item:
    """What a filter tests: a relationship (its predicate `type`, under several spellings) and
    the node at its far end (without labels, name and identifiers: the node is not judged, as for
    the nodes Connect joins). `props` are the node's literal values by lower-case property name
    (None when not loaded: property conditions are then not judged); `owns(name)` says whether
    the node's class has the property (None: unknown). `edge_props` are the relationship's own
    values (from RDF reification statements about it), by lower-case name; None when not loaded
    or when the KG has no such statements (`edge.` conditions are then not judged);
    `edge_owns(name)` says whether the relationship's type has the property."""

    type_names: tuple[str, ...] = ()
    labels: tuple[str, ...] = ()
    name: str | None = None
    identifiers: tuple[str, ...] = ()
    props: dict[str, list[Any]] | None = None
    owns: Callable[[str], bool | None] = field(default=lambda _name: None)
    edge_props: dict[str, list[Any]] | None = None
    edge_owns: Callable[[str], bool | None] = field(default=lambda _name: None)


def _num(v: Any) -> float | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).strip())
    except ValueError:
        return None


def _compare(value: Any, op: str, target: Any) -> bool:
    if op in ("contains", "starts with", "ends with"):
        a, b = str(value).lower(), str(target).lower()
        return b in a if op == "contains" else a.startswith(b) if op == "starts with" else a.endswith(b)
    if isinstance(target, bool):
        v = value if isinstance(value, bool) else str(value).lower() in ("true", "1", "yes")
        return (v == target) if op == "=" else (v != target) if op == "!=" else False
    na, nb = _num(value), _num(target)
    if na is not None and nb is not None:
        return {">": na > nb, ">=": na >= nb, "<": na < nb, "<=": na <= nb, "=": na == nb, "!=": na != nb}[op]
    a, b = str(value).lower(), str(target).lower()
    return {">": a > b, ">=": a >= b, "<": a < b, "<=": a <= b, "=": a == b, "!=": a != b}[op]


def _local(name: str) -> str:
    return re.split(r"[:#/]", name)[-1] if name else name


class Filter:
    """A parsed filter, callable on an Item: True keeps it."""

    def __init__(self, text: str, keys: set[str] | None = None):
        self.text = text.strip()
        self.ast = parse_filter(self.text)
        self.prop_names = sorted(self._props(self.ast))
        if keys is not None:
            known = {k.lower() for k in keys} | NAME_PROPS | ID_PROPS
            for name in self.prop_names:
                if name.lower() not in known and _local(name).lower() not in known:
                    close = difflib.get_close_matches(name.lower(), sorted(known), n=3, cutoff=0.6)
                    hint = f" Did you mean {', '.join(close)}?" if close else ""
                    raise FilterError(f"No property named {name!r} in these knowledge graphs.{hint}")

    def _props(self, node: tuple) -> set[str]:
        kind = node[0]
        if kind in ("or", "and"):
            return self._props(node[1]) | self._props(node[2])
        if kind == "not":
            return self._props(node[1])
        operand = node[1]
        while operand[0] == "abs":
            operand = operand[1]
        return {operand[2]} if operand[0] == "prop" else set()

    @property
    def needs_props(self) -> bool:
        """Whether it tests literal properties beyond name and identifier."""
        return any(n.lower() not in NAME_PROPS | ID_PROPS for n in self.prop_names)

    @property
    def tests_nodes(self) -> bool:
        return self._tests(self.ast, "node")

    @property
    def tests_types(self) -> bool:
        return self._tests(self.ast, "type")

    def _tests(self, node: tuple, what: str) -> bool:
        kind = node[0]
        if kind in ("or", "and"):
            return self._tests(node[1], what) or self._tests(node[2], what)
        if kind == "not":
            return self._tests(node[1], what)
        operand = node[1]
        while operand[0] == "abs":
            operand = operand[1]
        if what == "type":
            return operand[0] == "type"
        return operand[0] in ("label", "prop")

    def __call__(self, item: Item) -> bool:
        return self._eval(self.ast, item) is not False

    def _eval(self, node: tuple, item: Item) -> bool | None:
        """True / False, or None when not judged (counts as passing, also under `not`)."""
        kind = node[0]
        if kind == "or":
            a, b = self._eval(node[1], item), self._eval(node[2], item)
            if a is None and b is None:
                return None
            return a is not False or b is not False
        if kind == "and":
            a, b = self._eval(node[1], item), self._eval(node[2], item)
            if a is None and b is None:
                return None
            return a is not False and b is not False
        if kind == "not":
            v = self._eval(node[1], item)
            return None if v is None else not v
        _, operand, op, value = node
        absolute = False
        while operand[0] == "abs":
            absolute, operand = True, operand[1]
        values, judged = self._values(operand, item)
        if op is None:  # the property exists: strict, once the properties are known
            if operand[0] == "prop" and operand[1] == "edge":
                return None if item.edge_props is None else bool(values)
            if operand[0] == "prop" and item.props is None and operand[2].lower() not in NAME_PROPS | ID_PROPS:
                return None
            return bool(values)
        if not judged:
            return None
        if not values:
            return False
        if absolute:
            values = [abs(n) for v in values if (n := _num(v)) is not None]
        if op == "!=":
            return all(_compare(v, op, value) for v in values)
        return any(_compare(v, op, value) for v in values)

    def _values(self, operand: tuple, item: Item) -> tuple[list[Any], bool]:
        no_node = not (item.labels or item.name or item.identifiers)
        if operand[0] == "label":
            if no_node:
                return [], False
            return [x for lbl in item.labels for x in {lbl, _local(lbl)}], True
        if operand[0] == "type":
            if not item.type_names:
                return [], False
            return [x for t in item.type_names for x in {t, _local(t)}], True
        _, scope, name = operand
        lower = name.lower()
        if scope == "edge":
            if item.edge_props is None:
                return [], False
            values = item.edge_props.get(lower) or item.edge_props.get(_local(lower))
            if values:
                return list(values), True
            # As for nodes: strict only for relationships whose type has the property.
            return [], item.edge_owns(lower) is True
        if scope is None and item.edge_props:
            # An unscoped name that is the relationship's property (and not the node's).
            values = item.edge_props.get(lower) or item.edge_props.get(_local(lower))
            if values and not (item.props and (item.props.get(lower) or item.props.get(_local(lower)))):
                return list(values), True
        if no_node and lower in NAME_PROPS | ID_PROPS:
            return [], False
        if lower in NAME_PROPS:
            return ([item.name] if item.name else []), True
        if lower in ID_PROPS:
            return list(item.identifiers), True
        if item.props is None:
            return [], False
        values = item.props.get(lower)
        if values is None:
            values = item.props.get(_local(lower))
        if values:
            return list(values), True
        # Strict only for nodes whose class has the property; unknown or other classes pass. An
        # unscoped name can also be the relationship's: strict if its type has the property.
        return [], item.owns(lower) is True or (
            scope is None and item.edge_props is not None and item.edge_owns(lower) is True)
