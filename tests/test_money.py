"""Integer minor-unit precision tests and static zero-float audit."""
from __future__ import annotations

import ast
from pathlib import Path
import pytest

from centclear.money import currency_exponent, fee_rate_bps, format_minor_units, parse_minor_units


def test_classic_float_traps_exact() -> None:
    a = parse_minor_units("0.10", "USD")
    b = parse_minor_units("0.20", "USD")
    c = parse_minor_units("0.30", "USD")
    assert a + b == c == 30
    assert format_minor_units(a + b, "USD") == "0.30"


def test_ten_thousand_small_refunds_zero_drift() -> None:
    total = sum(parse_minor_units("-0.19", "USD") for _ in range(10_000))
    assert total == -190_000
    assert format_minor_units(total, "USD") == "-1900.00"


def test_zero_and_three_decimal_currencies() -> None:
    assert currency_exponent("JPY") == 0
    assert parse_minor_units("12500", "JPY") == 12500
    assert format_minor_units(-12500, "JPY") == "-12500"

    assert currency_exponent("KWD") == 3
    assert parse_minor_units("12.345", "KWD") == 12345
    assert format_minor_units(12345, "KWD") == "12.345"


def test_parentheses_symbols_and_sub_minor_rejection() -> None:
    assert parse_minor_units("($1,234.56)", "USD") == -123456
    assert parse_minor_units("€99.90", "EUR") == 9990
    assert parse_minor_units("10.5000", "USD") == 1050
    with pytest.raises(ValueError):
        parse_minor_units("10.505", "USD")
    with pytest.raises(ValueError):
        parse_minor_units("10.5", "JPY")


def test_basis_points_integer_math() -> None:
    assert fee_rate_bps(-980, 20000) == 490  # 4.90%
    assert fee_rate_bps(-290, 10000) == 290  # 2.90%
    assert fee_rate_bps(0, 0) == 0


def test_zero_float_usage_in_core_ast() -> None:
    """Static AST assertion: zero float() calls or float literals inside src/centclear."""
    src_dir = Path(__file__).resolve().parents[1] / "src" / "centclear"
    for py_file in src_dir.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, float):
                pytest.fail(f"Float literal {node.value!r} forbidden in {py_file}:{node.lineno}")
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "float":
                pytest.fail(f"float() call forbidden in {py_file}:{node.lineno}")
