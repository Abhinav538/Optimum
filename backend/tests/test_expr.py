from __future__ import annotations

import pytest

from app.ir.expr import ExprSyntaxError, dump, parse_bindings, parse_expression


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("40*x + 30*y", "(+ (* 40 x) (* 30 y))"),
        ("2x + y", "(+ (* 2 x) y)"),
        ("-2x", "(* (neg 2) x)"),
        ("x - -y", "(- x (neg y))"),
        ("3(x + y)", "(* 3 (paren (+ x y)))"),
        ("2.5e3 * x / 2", "(/ (* 2500 x) 2)"),
        ("a * b - c", "(- (* a b) c)"),
        ("x × 2 − y", "(- (* x 2) y)"),
        ("sum(j in Markets: cost[i,j] * ship[i,j])", "(sum [j:Markets] (* cost[i,j] ship[i,j]))"),
        ("sum(i in P, j in M: x[i,j])", "(sum [i:P j:M] x[i,j])"),
        ("inv[t-1] + make[t] - inv[t]", "(- (+ inv[t-1] make[t]) inv[t])"),
        ("x['New York', j] + d[2024]", "(+ x['New York',j] d['2024'])"),
        ("1_000 * x", "(* 1000 x)"),
    ],
)
def test_parses(source: str, expected: str) -> None:
    assert dump(parse_expression(source)) == expected


@pytest.mark.parametrize(
    ("source", "fragment", "at"),
    [
        ("x^2", "Powers are not allowed", 1),
        ("x**2", "Powers are not allowed", 1),
        ("2x + y <= 5", "belong in the constraint's 'sense'", 7),
        ("x y", "Missing operator before 'y'", 2),
        ("sum(j Markets: x[j])", "Expected 'in' after index 'j'", 6),
        ("sum(j in Markets x[j])", "Unexpected 'x' in index bindings", 17),
        ("(x + y", "Expected ')'", 6),
        ("", "empty", 0),
        ("x[t-1.5]", "whole numbers", 4),
        ("x + 'Seattle'", "Quoted names are only allowed", 4),
        ("x $ y", "Unexpected character", 2),
    ],
)
def test_syntax_errors_point_at_the_problem(source: str, fragment: str, at: int) -> None:
    with pytest.raises(ExprSyntaxError) as info:
        parse_expression(source)
    assert fragment in info.value.message
    assert info.value.start == at


def test_spans_cover_source() -> None:
    src = "profit_a*x + profit_b*y"
    node = parse_expression(src)
    assert (node.start, node.end) == (0, len(src))


def test_bindings() -> None:
    bindings = parse_bindings("i in Plants, t in Periods")
    assert [(b.index, b.set_name) for b in bindings] == [("i", "Plants"), ("t", "Periods")]
    assert parse_bindings("") == []
    with pytest.raises(ExprSyntaxError):
        parse_bindings("i in Plants j in Periods")


def test_expression_length_limit() -> None:
    with pytest.raises(ExprSyntaxError, match="too long"):
        parse_expression("x + " * 2000 + "x")
