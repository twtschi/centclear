"""Exact integer minor-unit currency arithmetic (zero floating-point math)."""
from __future__ import annotations

import re

# ISO-4217 0-decimal currencies (plus MGA per Stripe/payment-gateway 0-decimal convention)
ZERO_DECIMAL_CURRENCIES: frozenset[str] = frozenset({
    "BIF", "CLP", "DJF", "GNF", "ISK", "JPY", "KMF", "KRW", "MGA",
    "PYG", "RWF", "UGX", "VND", "VUV", "XAF", "XOF", "XPF",
})

THREE_DECIMAL_CURRENCIES: frozenset[str] = frozenset({
    "BHD", "IQD", "JOD", "KWD", "LYD", "OMR", "TND",
})

_AMOUNT_RE = re.compile(r"^\s*([+-]?)\s*(?:([0-9]+)(?:\.([0-9]+))?|\.([0-9]+))\s*$")


def currency_exponent(currency: str) -> int:
    code = currency.strip().upper()
    if code in ZERO_DECIMAL_CURRENCIES:
        return 0
    if code in THREE_DECIMAL_CURRENCIES:
        return 3
    return 2


def parse_minor_units(raw: str | int, currency: str = "USD") -> int:
    """Parse a decimal money string into exact integer minor units without float.

    Accepts optional currency symbols ($/€/£), thousands commas, accounting
    parentheses e.g. '(12.34)' -> -1234, and leading/trailing whitespace.
    Rejects precision exceeding the currency's minor unit exponent unless
    trailing extra digits are all zeros.
    """
    if isinstance(raw, bool):
        raise TypeError("Boolean is not a valid monetary amount")
    if isinstance(raw, int):
        return raw
    if not isinstance(raw, str):
        raise TypeError(f"Expected str or int for monetary amount, got {type(raw).__name__}")

    cleaned = raw.strip()
    if not cleaned:
        return 0

    in_parens = False
    negative = False
    if cleaned.startswith("(") and cleaned.endswith(")"):
        in_parens = True
        negative = True
        cleaned = cleaned[1:-1].strip()

    # Strip common currency symbols and thousands separators
    cleaned = cleaned.replace(",", "")
    for sym in ("$", "€", "£", "¥", "US$", "CA$", "A$"):
        if cleaned.startswith(sym):
            cleaned = cleaned[len(sym):].strip()
        elif cleaned.startswith("-" + sym):
            cleaned = "-" + cleaned[len(sym) + 1:].strip()
        elif cleaned.startswith("+" + sym):
            cleaned = "+" + cleaned[len(sym) + 1:].strip()

    match = _AMOUNT_RE.match(cleaned)
    if not match:
        raise ValueError(f"Invalid monetary amount: {raw!r}")

    sign_str, whole_str, frac_str, leading_dot_frac = match.groups()
    if in_parens and sign_str == "-":
        raise ValueError(f"Invalid double-negative monetary amount: {raw!r}")
    if sign_str == "-":
        negative = True

    whole_part = whole_str or "0"
    exp = currency_exponent(currency)
    frac = frac_str if frac_str is not None else (leading_dot_frac or "")

    if len(frac) > exp:
        extra = frac[exp:]
        if any(ch != "0" for ch in extra):
            raise ValueError(
                f"Sub-minor-unit precision rejected for {currency} (exp={exp}): {raw!r}"
            )
        frac = frac[:exp]
    else:
        frac = frac.ljust(exp, "0")

    scale = 10 ** exp
    minor = int(whole_part) * scale + (int(frac) if frac else 0)
    return -minor if negative and minor != 0 else minor


def format_minor_units(minor: int, currency: str = "USD") -> str:
    """Format exact integer minor units as canonical decimal string (e.g. -1234 -> '-12.34')."""
    if isinstance(minor, bool) or not isinstance(minor, int):
        raise TypeError(f"Expected int minor units, got {type(minor).__name__}")
    exp = currency_exponent(currency)
    sign = "-" if minor < 0 else ""
    abs_val = abs(minor)
    if exp == 0:
        return f"{sign}{abs_val}"
    scale = 10 ** exp
    whole = abs_val // scale
    frac = abs_val % scale
    return f"{sign}{whole}.{str(frac).zfill(exp)}"


def fee_rate_bps(fee_minor: int, gross_minor: int) -> int:
    """Compute effective fee rate in integer basis points (100 bps = 1.00%), rounded half-up."""
    if gross_minor <= 0:
        return 0
    numerator = abs(fee_minor) * 10_000
    # Integer half-up division
    return (numerator + (gross_minor // 2)) // gross_minor
