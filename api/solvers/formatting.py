import re

import sympy as sp

MAX_SAFE_INTEGER = 2**53 - 1  # larger ints lose digits when JavaScript parses them


def _terminates(q: int) -> bool:
    for p in (2, 5):
        while q % p == 0:
            q //= p
    return q == 1


def _decimal(value: sp.Expr) -> str:
    """Twelve significant digits without trailing zeros or binary noise."""
    text = str(sp.N(value, 12))
    mantissa, e, exponent = text.partition("e")
    if "." in mantissa:
        mantissa = mantissa.rstrip("0").rstrip(".")
    return mantissa + e + exponent


def format_number(value: sp.Expr, prefer_decimal: bool = False) -> int | float | str:
    if value.is_Integer:
        n = int(value)
        return n if abs(n) <= MAX_SAFE_INTEGER else str(n)
    if value.is_Rational:
        if _terminates(value.q) and (prefer_decimal or value.q in (2, 4, 5, 10, 20, 100)):
            if abs(value.p) < 10**12 and value.q < 10**12:
                return float(value) if 1e-6 <= abs(value) < 1e15 else _decimal(value)
            return _decimal(value)
        if len(str(value)) > 60:
            return _decimal(value)
        exact = _terminates(value.q) and value.q < 10**12
        return f"{value} {'=' if exact else '≈'} {_decimal(value)}"
    if value.is_Float:
        return _decimal(value)
    if value.is_real is False:
        re_part, im_part = value.as_real_imag()
        simple = len(str(value)) < 12 and not value.has(sp.Pow, sp.Function)
        approx = sp.N(re_part, 10) + sp.N(im_part, 10) * sp.I
        return str(value) if simple else f"{value} ≈ {approx}"
    if len(str(value)) > 120:
        return f"≈ {_decimal(value)}"
    return f"{value} ≈ {_decimal(value)}"


_PRETTY = [
    (re.compile(r"\*\*"), "^"),
    (re.compile(r"\bexp\("), "e^("),
    (re.compile(r"\blog\("), "ln("),
    (re.compile(r"\bAbs\("), "abs("),
    (re.compile(r"\bzoo\b"), "undefined"),
    (re.compile(r"\boo\b"), "∞"),
    (re.compile(r"\bpi\b"), "π"),
    (re.compile(r"\bsqrt\("), "√("),
    (re.compile(r"\bI\b"), "i"),
    (re.compile(r"\bE\b"), "e"),
]


def pretty(text: str) -> str:
    """SymPy syntax -> what a person would write. Display only."""
    for pattern, replacement in _PRETTY:
        text = pattern.sub(replacement, text)
    return text
