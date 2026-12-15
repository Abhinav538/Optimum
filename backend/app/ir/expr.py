"""A tiny, safe language for linear expressions.

Grammar (EBNF)::

    expression := term (("+" | "-") term)*
    term       := unary (("*" | "/") unary | <implicit product>)*
    unary      := ("-" | "+") unary | primary
    primary    := NUMBER
                | "sum" "(" bindings ":" expression ")"
                | NAME [ "[" index ("," index)* "]" ]
                | "(" expression ")"
    bindings   := NAME "in" NAME ("," NAME "in" NAME)*
    index      := NAME [("+" | "-") INTEGER]    -- bound index, optionally lagged: inv[t-1]
                | STRING | NUMBER                -- literal set element: x['New York'], d[2024]

Examples: ``40*x + 30*y``, ``2x + y``, ``sum(j in Markets: cost[i,j] * ship[i,j])``,
``inv[t-1] + make[t] - inv[t]``.

Implicit products are allowed after a number or a closing parenthesis (``2x``,
``3(x + y)``). The parser only builds an AST; meaning (which names are
variables, which are parameters, linearity) is decided in ``app.ir.semantics``.
Nothing here ever calls ``eval``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Union

MAX_EXPRESSION_LENGTH = 4000


class ExprSyntaxError(ValueError):
    """Raised for malformed expressions; ``start``/``end`` index into the source string."""

    def __init__(self, message: str, start: int, end: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.start = start
        self.end = end if end is not None else start + 1


# --------------------------------------------------------------------------- AST


@dataclass(frozen=True)
class Num:
    value: float
    start: int
    end: int


@dataclass(frozen=True)
class IndexTok:
    """One position inside ``name[...]``.

    ``text`` is either a bound index name (``i``) or a literal element. ``quoted``
    elements (``'New York'``) and numeric elements (``2024``) are always literals.
    """

    text: str
    offset: int
    quoted: bool
    start: int
    end: int


@dataclass(frozen=True)
class Ref:
    name: str
    indices: tuple[IndexTok, ...] | None  # None: no brackets were written
    start: int
    end: int


@dataclass(frozen=True)
class Neg:
    operand: Node
    start: int
    end: int


@dataclass(frozen=True)
class BinOp:
    op: str  # one of + - * /
    left: Node
    right: Node
    start: int
    end: int


@dataclass(frozen=True)
class Binding:
    index: str
    set_name: str
    start: int
    end: int


@dataclass(frozen=True)
class Sum:
    bindings: tuple[Binding, ...]
    body: Node
    start: int
    end: int


@dataclass(frozen=True)
class Paren:
    """Explicit parentheses, kept so renderers can reproduce the author's grouping."""

    inner: Node
    start: int
    end: int


Node = Union[Num, Ref, Neg, BinOp, Sum, Paren]  # noqa: UP007 - recursive alias


# ------------------------------------------------------------------------- lexer


@dataclass(frozen=True)
class Token:
    kind: str  # NUM, NAME, STR, OP, EOF
    text: str
    start: int
    end: int


_SINGLE_CHAR_OPS = set("+-*/()[],:")
_UNICODE_OPS = {"×": "*", "·": "*", "⋅": "*", "−": "-", "–": "-", "÷": "/"}


def tokenize(source: str) -> list[Token]:
    if len(source) > MAX_EXPRESSION_LENGTH:
        raise ExprSyntaxError(
            f"Expression is too long ({len(source)} characters; limit {MAX_EXPRESSION_LENGTH}).", 0
        )
    tokens: list[Token] = []
    i, n = 0, len(source)
    while i < n:
        ch = source[i]
        if ch.isspace():
            i += 1
            continue
        if ch.isdigit() or (ch == "." and i + 1 < n and source[i + 1].isdigit()):
            j = i
            while j < n and (source[j].isdigit() or source[j] == "_"):
                j += 1
            if j < n and source[j] == "." and j + 1 <= n:
                j += 1
                while j < n and source[j].isdigit():
                    j += 1
            if j < n and source[j] in "eE":
                k = j + 1
                if k < n and source[k] in "+-":
                    k += 1
                if k < n and source[k].isdigit():
                    j = k
                    while j < n and source[j].isdigit():
                        j += 1
            tokens.append(Token("NUM", source[i:j].replace("_", ""), i, j))
            i = j
            continue
        if ch.isalpha() or ch == "_":
            j = i
            while j < n and (source[j].isalnum() or source[j] == "_"):
                j += 1
            tokens.append(Token("NAME", source[i:j], i, j))
            i = j
            continue
        if ch in "'\"":
            j = source.find(ch, i + 1)
            if j == -1:
                raise ExprSyntaxError("Unterminated quoted element name.", i, n)
            tokens.append(Token("STR", source[i + 1 : j], i, j + 1))
            i = j + 1
            continue
        if ch == "^" or source.startswith("**", i):
            width = 2 if source.startswith("**", i) else 1
            raise ExprSyntaxError(
                "Powers are not allowed: the model must be linear (no x^2 or x**2).", i, i + width
            )
        if ch in "<>=≤≥!":
            j = i + 1
            while j < n and source[j] in "<>=":
                j += 1
            raise ExprSyntaxError(
                "Relations (<=, >=, ==) belong in the constraint's 'sense' field, not inside an expression.",
                i,
                j,
            )
        if ch in _UNICODE_OPS:
            tokens.append(Token("OP", _UNICODE_OPS[ch], i, i + 1))
            i += 1
            continue
        if ch in _SINGLE_CHAR_OPS:
            tokens.append(Token("OP", ch, i, i + 1))
            i += 1
            continue
        raise ExprSyntaxError(f"Unexpected character {ch!r}.", i)
    tokens.append(Token("EOF", "", n, n))
    return tokens


# ------------------------------------------------------------------------ parser


class _Parser:
    def __init__(self, source: str) -> None:
        self.source = source
        self.tokens = tokenize(source)
        self.pos = 0

    # -- helpers
    @property
    def tok(self) -> Token:
        return self.tokens[self.pos]

    def _advance(self) -> Token:
        tok = self.tokens[self.pos]
        self.pos += 1
        return tok

    def _is_op(self, text: str) -> bool:
        return self.tok.kind == "OP" and self.tok.text == text

    def _expect_op(self, text: str, context: str) -> Token:
        if not self._is_op(text):
            found = self.tok.text or "end of expression"
            raise ExprSyntaxError(
                f"Expected '{text}' {context}, found '{found}'.", self.tok.start, self.tok.end
            )
        return self._advance()

    def _expect_name(self, context: str) -> Token:
        if self.tok.kind != "NAME":
            found = self.tok.text or "end of expression"
            raise ExprSyntaxError(
                f"Expected a name {context}, found '{found}'.", self.tok.start, self.tok.end
            )
        return self._advance()

    # -- grammar
    def parse_expression_root(self) -> Node:
        if self.tok.kind == "EOF":
            raise ExprSyntaxError("Expression is empty.", 0, max(1, len(self.source)))
        node = self.expression()
        if self.tok.kind != "EOF":
            raise ExprSyntaxError(
                f"Unexpected '{self.tok.text}' -- is an operator missing?",
                self.tok.start,
                self.tok.end,
            )
        return node

    def expression(self) -> Node:
        node = self.term()
        while self._is_op("+") or self._is_op("-"):
            op = self._advance().text
            right = self.term()
            node = BinOp(op, node, right, node.start, right.end)
        return node

    def term(self) -> Node:
        node = self.unary()
        while True:
            if self._is_op("*") or self._is_op("/"):
                op = self._advance().text
                right = self.unary()
                node = BinOp(op, node, right, node.start, right.end)
                continue
            # implicit product: "2x", "-2x", "2 sum(...)", "3(x + y)", "(a)(b)"
            ends_with_number_or_paren = _ends_with_number_or_paren(node)
            starts_operand = self.tok.kind == "NAME" or self._is_op("(")
            if ends_with_number_or_paren and starts_operand:
                right = self.unary()
                node = BinOp("*", node, right, node.start, right.end)
                continue
            if self.tok.kind in ("NAME", "NUM") and not ends_with_number_or_paren:
                raise ExprSyntaxError(
                    f"Missing operator before '{self.tok.text}' (use '*' for multiplication).",
                    self.tok.start,
                    self.tok.end,
                )
            return node

    def unary(self) -> Node:
        if self._is_op("-"):
            start = self._advance().start
            operand = self.unary()
            return Neg(operand, start, operand.end)
        if self._is_op("+"):
            self._advance()
            return self.unary()
        return self.primary()

    def primary(self) -> Node:
        tok = self.tok
        if tok.kind == "NUM":
            self._advance()
            try:
                value = float(tok.text)
            except ValueError as exc:  # pragma: no cover - lexer guarantees digits
                raise ExprSyntaxError(f"Invalid number '{tok.text}'.", tok.start, tok.end) from exc
            return Num(value, tok.start, tok.end)
        if tok.kind == "NAME":
            if (
                tok.text == "sum"
                and self.tokens[self.pos + 1].kind == "OP"
                and self.tokens[self.pos + 1].text == "("
            ):
                return self.sum_expr()
            return self.reference()
        if self._is_op("("):
            start = self._advance().start
            if self._is_op(")"):
                raise ExprSyntaxError("Empty parentheses.", start, self.tok.end)
            inner = self.expression()
            end = self._expect_op(")", "to close '('").end
            return Paren(inner, start, end)
        if tok.kind == "STR":
            raise ExprSyntaxError(
                "Quoted names are only allowed inside [...] as set elements.", tok.start, tok.end
            )
        found = tok.text or "end of expression"
        raise ExprSyntaxError(
            f"Expected a number, name or '(' but found '{found}'.", tok.start, tok.end
        )

    def sum_expr(self) -> Node:
        start = self._advance().start  # 'sum'
        self._expect_op("(", "after 'sum'")
        bindings = self.bindings(terminators=(":",))
        self._expect_op(":", "after the sum's index bindings, as in sum(j in Markets: ...)")
        body = self.expression()
        end = self._expect_op(")", "to close sum(...)").end
        return Sum(tuple(bindings), body, start, end)

    def bindings(self, terminators: tuple[str, ...]) -> list[Binding]:
        result: list[Binding] = []
        while True:
            index = self._expect_name("for the index (as in 'j in Markets')")
            if not (self.tok.kind == "NAME" and self.tok.text == "in"):
                found = self.tok.text or "end of expression"
                raise ExprSyntaxError(
                    f"Expected 'in' after index '{index.text}', found '{found}'.",
                    self.tok.start,
                    self.tok.end,
                )
            self._advance()
            set_tok = self._expect_name(f"for the set that '{index.text}' ranges over")
            result.append(Binding(index.text, set_tok.text, index.start, set_tok.end))
            if self._is_op(","):
                self._advance()
                continue
            if self.tok.kind == "EOF" or any(self._is_op(t) for t in terminators):
                return result
            raise ExprSyntaxError(
                f"Unexpected '{self.tok.text}' in index bindings.", self.tok.start, self.tok.end
            )

    def reference(self) -> Node:
        name = self._advance()
        if not self._is_op("["):
            return Ref(name.text, None, name.start, name.end)
        self._advance()
        indices: list[IndexTok] = []
        while True:
            indices.append(self.index_token())
            if self._is_op(","):
                self._advance()
                continue
            end = self._expect_op("]", f"to close the index list of '{name.text}'").end
            return Ref(name.text, tuple(indices), name.start, end)

    def index_token(self) -> IndexTok:
        tok = self.tok
        if tok.kind == "STR":
            self._advance()
            return IndexTok(tok.text, 0, True, tok.start, tok.end)
        if tok.kind == "NUM":
            self._advance()
            text = tok.text
            if text.endswith(".0"):
                text = text[:-2]
            return IndexTok(text, 0, True, tok.start, tok.end)
        if tok.kind == "NAME":
            self._advance()
            if self._is_op("+") or self._is_op("-"):
                sign = 1 if self._advance().text == "+" else -1
                if self.tok.kind != "NUM" or not self.tok.text.isdigit():
                    raise ExprSyntaxError(
                        "Index offsets must be whole numbers, as in t-1.",
                        self.tok.start,
                        self.tok.end,
                    )
                amount = int(self._advance().text)
                return IndexTok(
                    tok.text, sign * amount, False, tok.start, self.tokens[self.pos - 1].end
                )
            return IndexTok(tok.text, 0, False, tok.start, tok.end)
        found = tok.text or "end of expression"
        raise ExprSyntaxError(
            f"Expected an index or element name, found '{found}'.", tok.start, tok.end
        )


def _ends_with_number_or_paren(node: Node) -> bool:
    if isinstance(node, Num | Paren):
        return True
    if isinstance(node, Neg):
        return _ends_with_number_or_paren(node.operand)
    if isinstance(node, BinOp) and node.op in ("*", "/"):
        return _ends_with_number_or_paren(node.right)
    return False


def parse_expression(source: str) -> Node:
    """Parse a linear expression string into an AST (raises ``ExprSyntaxError``)."""
    return _Parser(source).parse_expression_root()


def parse_bindings(source: str) -> list[Binding]:
    """Parse a ``forall`` clause such as ``"i in Plants, t in Periods"``."""
    parser = _Parser(source)
    if parser.tok.kind == "EOF":
        return []
    result = parser.bindings(terminators=())
    if parser.tok.kind != "EOF":
        raise ExprSyntaxError(f"Unexpected '{parser.tok.text}'.", parser.tok.start, parser.tok.end)
    return result


def walk(node: Node) -> list[Node]:
    """All nodes of the tree, pre-order."""
    out: list[Node] = [node]
    if isinstance(node, Neg):
        out.extend(walk(node.operand))
    elif isinstance(node, BinOp):
        out.extend(walk(node.left))
        out.extend(walk(node.right))
    elif isinstance(node, Sum):
        out.extend(walk(node.body))
    elif isinstance(node, Paren):
        out.extend(walk(node.inner))
    return out


def unparen(node: Node) -> Node:
    while isinstance(node, Paren):
        node = node.inner
    return node


def dump(node: Node) -> str:
    """Compact S-expression form, handy in tests and error messages."""
    if isinstance(node, Num):
        return f"{node.value:g}"
    if isinstance(node, Ref):
        if node.indices is None:
            return node.name
        parts = []
        for tok in node.indices:
            text = repr(tok.text) if tok.quoted else tok.text
            parts.append(f"{text}{tok.offset:+d}" if tok.offset else text)
        return f"{node.name}[{','.join(parts)}]"
    if isinstance(node, Neg):
        return f"(neg {dump(node.operand)})"
    if isinstance(node, BinOp):
        return f"({node.op} {dump(node.left)} {dump(node.right)})"
    if isinstance(node, Sum):
        heads = " ".join(f"{b.index}:{b.set_name}" for b in node.bindings)
        return f"(sum [{heads}] {dump(node.body)})"
    return f"(paren {dump(node.inner)})"
