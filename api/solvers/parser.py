"""Turns user-supplied math text into SymPy objects.

SymPy's own parse_expr runs eval() on its input, so it must never see user text.
This is a small recursive-descent parser that can only build math.
"""
import re

import sympy as sp

MAX_LENGTH = 500
MAX_DEPTH = 40
MAX_BITS = 13000  # ~3900 digits, under Python's 4300-digit int-to-str limit
MAX_SYMBOLIC_POWER = 200
MAX_FACTORIAL = 1400

class LimitError(ValueError):
    """Clearly math, but not something that can be computed here."""


CONSTANTS = {
    "pi": sp.pi, "e": sp.E, "E": sp.E, "i": sp.I,
    "infinity": sp.oo, "infty": sp.oo, "inf": sp.oo, "oo": sp.oo,
}


def _cbrt(x):
    return sp.real_root(x, 3)


def _factorial(x):
    if x.is_number:
        if not (x.is_integer and x >= 0):
            raise LimitError("Factorials need a non-negative whole number.")
        if x > MAX_FACTORIAL:
            raise LimitError(f"Factorials above {MAX_FACTORIAL}! are too large to compute here.")
    return sp.factorial(x)


def _choose(n, k):
    _factorial(n)
    _factorial(k)
    return sp.binomial(n, k)


def _permute(n, k):
    _factorial(k)
    if n.is_number and k.is_number and k > n:
        return sp.Integer(0)
    return _factorial(n) / _factorial(n - k)


def _mod(a, b):
    if b == 0:
        raise ValueError("Modulo by zero is undefined.")
    return sp.Mod(a, b)


def _log(x, base=None):
    return sp.log(x) if base is None else sp.log(x, base)


def _gcd(*xs):
    return sp.gcd(list(xs))


def _lcm(*xs):
    return sp.lcm(list(xs))


# name -> (function, min args, max args)
FUNCTIONS = {
    name: (fn, 1, 1)
    for name, fn in {
        "sin": sp.sin, "cos": sp.cos, "tan": sp.tan,
        "sec": sp.sec, "csc": sp.csc, "cot": sp.cot,
        "asin": sp.asin, "acos": sp.acos, "atan": sp.atan,
        "arcsin": sp.asin, "arccos": sp.acos, "arctan": sp.atan,
        "sinh": sp.sinh, "cosh": sp.cosh, "tanh": sp.tanh,
        "ln": sp.log, "exp": sp.exp, "sqrt": sp.sqrt, "cbrt": _cbrt,
        "abs": sp.Abs, "floor": sp.floor, "ceil": sp.ceiling, "ceiling": sp.ceiling,
        "log2": lambda x: sp.log(x, 2), "log10": lambda x: sp.log(x, 10),
        "factorial": _factorial,
    }.items()
}
FUNCTIONS.update({
    "log": (_log, 1, 2),
    "gcd": (_gcd, 2, 20),
    "lcm": (_lcm, 2, 20),
    "min": (sp.Min, 1, 20),
    "max": (sp.Max, 1, 20),
    "mod": (_mod, 2, 2),
    "ncr": (_choose, 2, 2),
    "npr": (_permute, 2, 2),
    "root": (lambda x, n: sp.real_root(x, n), 2, 2),
})
INVERSES = {"sin": "asin", "cos": "acos", "tan": "atan"}

UNICODE = {
    "×": "*", "·": "*", "⋅": "*", "∗": "*", "÷": "/", "−": "-", "–": "-", "—": "-",
    "π": " pi ", "∞": " infinity ", "√": " sqrt ", "∛": " cbrt ", "°": " degrees ",
    "²": "^2", "³": "^3", "⁴": "^4", "⁵": "^5", "½": "(1/2)", "¼": "(1/4)", "¾": "(3/4)",
    "≤": "<=", "≥": ">=", "≠": "!=", " ": " ", "’": "'", "θ": " theta ", "φ": " phi ", "ϕ": " phi ",
}

TOKEN = re.compile(
    r"\s*(?:(?P<num>(?:\d+\.?\d*|\.\d+)(?:[eE][+-]\d+|[eE]\d+(?![\w]))?)"
    r"|(?P<name>[A-Za-z]+(?:10|2)(?=\s*\()|[A-Za-z]+)"
    r"|(?P<op>\*\*|[-+*/^!%(),|_]))"
)


def normalize_unicode(text: str) -> str:
    for src, dst in UNICODE.items():
        text = text.replace(src, dst)
    return text


def strip_thousands(text: str) -> str:
    return re.sub(r"(?<![\d.,])\d{1,3}(?:,\d{3})+(?![\d,])", lambda m: m.group().replace(",", ""), text)


def _number(text: str) -> sp.Rational:
    if "e" in text.lower() and abs(int(re.split("[eE]", text)[1])) > 3000:
        raise LimitError("That number is too large to compute here.")
    return sp.Rational(text)


def _split_name(name: str) -> list[str]:
    """Split 'xy' or 'xsin' into parts. Words are rejected, never split into letters."""
    if len(name) == 1 or name.lower() in FUNCTIONS or name.lower() in CONSTANTS:
        return [name]
    if name in ("theta", "phi", "degrees", "degree", "deg", "mod"):
        return [name]
    for fn in sorted(FUNCTIONS, key=len, reverse=True):
        if name.endswith(fn) and len(name) - len(fn) <= 2 and set(name[: -len(fn)]) <= set("xyzt"):
            return [*name[: -len(fn)], fn]
    for fn in ("sin", "cos", "tan", "sec", "csc", "cot", "ln", "log", "sqrt"):
        if name[:-1] == fn and name[-1] in "xyzt":
            return [fn, name[-1]]
    if len(name) == 2 and name[0] in "abckmn" and name[1] in "xyzt":
        return list(name)
    if name.endswith("pi") and set(name[:-2]) <= set("xyzt"):
        return [*name[:-2], "pi"]
    if len(name) <= 3 and set(name) <= set("xyzte"):
        return list(name)
    # 'ab', 'bc' style products of coefficients
    if len(name) == 2 and set(name) <= set("abc"):
        return list(name)
    raise ValueError(f"I don't recognize '{name}' as math.")


def _tokenize(text: str) -> list[tuple[str, str]]:
    tokens, pos = [], 0
    text = text.rstrip()
    while pos < len(text):
        m = TOKEN.match(text, pos)
        if not m:
            raise ValueError(f"Unexpected character {text[pos:].strip()[:1]!r}.")
        if m.lastgroup == "name":
            tokens += [("name", part) for part in _split_name(m.group("name"))]
        else:
            tokens.append((m.lastgroup, m.group(m.lastgroup)))
        pos = m.end()
    return tokens


def safe_pow(base, exp):
    if exp.is_number and exp.is_finite is not False and abs(sp.N(exp)) > 1:
        size = abs(float(sp.re(sp.N(exp))))
        if base.is_Rational and base not in (0, 1, -1):
            bits = max(abs(base.p).bit_length(), base.q.bit_length())
            if exp.is_Rational and size * bits > MAX_BITS:
                raise LimitError("That power is too large to compute exactly.")
        elif not base.is_number and size > MAX_SYMBOLIC_POWER:
            raise LimitError(f"Powers above {MAX_SYMBOLIC_POWER} of a variable aren't supported.")
        elif base.is_number and not base.is_Rational and size > 10000:
            raise LimitError("That power is too large to compute here.")
    return sp.Pow(base, exp)


class _Parser:
    def __init__(self, text: str):
        self.tokens = _tokenize(text)
        self.pos = 0
        self.depth = 0
        self.in_abs = 0

    def peek(self):
        return self.tokens[self.pos] if self.pos < len(self.tokens) else ("end", "")

    def accept(self, *values):
        kind, value = self.peek()
        if kind == "op" and value in values:
            self.pos += 1
            return value
        return None

    def expect(self, value):
        if not self.accept(value):
            raise ValueError(f"Expected '{value}'. Check that brackets are balanced.")

    def parse(self):
        if not self.tokens:
            raise ValueError("Expression cannot be empty.")
        expr = self.sum()
        if self.peek()[0] != "end":
            raise ValueError(f"Unexpected '{self.peek()[1]}'.")
        return expr

    def sum(self):
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise LimitError("That expression is nested too deeply.")
        expr = self.product()
        while op := self.accept("+", "-"):
            right = self.product()
            expr = expr + right if op == "+" else expr - right
        self.depth -= 1
        return expr

    def starts_operand(self):
        kind, value = self.peek()
        if kind == "name":
            return value != "mod"
        return kind == "num" or (kind == "op" and (value == "(" or (value == "|" and not self.in_abs)))

    def product(self):
        expr = self.unary()
        while True:
            if self.accept("*"):
                expr = expr * self.unary()
            elif self.accept("/"):
                expr = expr / self.unary()
            elif self.accept("%") or self.peek() == ("name", "mod"):
                if self.peek() == ("name", "mod"):
                    self.pos += 1
                expr = _mod(expr, self.unary())
            elif self.starts_operand():
                if self.peek()[0] == "num" and self.tokens[self.pos - 1][0] == "num":
                    raise ValueError("Two numbers in a row need an operator between them.")
                expr = expr * self.power()
            else:
                return expr

    def unary(self):
        sign = 1
        while op := self.accept("+", "-"):
            sign = -sign if op == "-" else sign
        value = self.power()
        return -value if sign < 0 else value

    def power(self):
        base = self.postfix()
        if self.accept("^", "**"):
            return safe_pow(base, self.exponent())
        return base

    def exponent(self):
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise LimitError("That expression is nested too deeply.")
        value = self.unary()  # right-associative, and allows 2^-3
        self.depth -= 1
        return value

    def postfix(self):
        value = self.atom()
        while True:
            kind, text = self.peek()
            if (kind, text) == ("op", "!"):
                self.pos += 1
                value = _factorial(value)
            elif (kind, text) == ("op", "%") and not self._operand_after_percent():
                self.pos += 1
                value = value / 100
            elif kind == "name" and text in ("degrees", "degree", "deg"):
                self.pos += 1
                value = value * sp.pi / 180
            else:
                return value

    def _operand_after_percent(self):
        if self.pos + 1 >= len(self.tokens):
            return False
        kind, value = self.tokens[self.pos + 1]
        return kind in ("num", "name") or value == "("

    def atom(self):
        kind, value = self.peek()
        if kind == "num":
            self.pos += 1
            return _number(value)
        if kind == "name":
            self.pos += 1
            lowered = value.lower()
            if lowered in FUNCTIONS:
                return self.call(lowered)
            if value in CONSTANTS or (len(value) > 1 and lowered in CONSTANTS):
                return CONSTANTS.get(value, CONSTANTS.get(lowered))
            if value in ("degrees", "degree", "deg", "mod"):
                raise ValueError(f"Unexpected '{value}'.")
            return sp.Symbol(value)
        if self.accept("("):
            outer, self.in_abs = self.in_abs, 0
            value = self.sum()
            self.expect(")")
            self.in_abs = outer
            return value
        if self.accept("|"):
            self.in_abs += 1
            value = self.sum()
            self.expect("|")
            self.in_abs -= 1
            return sp.Abs(value)
        raise ValueError(f"Unexpected '{value}'." if value else "The expression looks incomplete.")

    def call(self, name):
        base = None
        outer_power = None
        if name == "log" and self.accept("_"):
            base = self.atom()
        if self.accept("^", "**"):
            outer_power = self.unary_atom()
            if outer_power == -1 and name in INVERSES:
                name, outer_power = INVERSES[name], None
        fn, low, high = FUNCTIONS[name]
        if self.accept("("):
            outer, self.in_abs = self.in_abs, 0
            args = [self.sum()]
            while self.accept(","):
                args.append(self.sum())
            self.expect(")")
            self.in_abs = outer
        else:
            args = [self.bare_argument()]
        if base is not None:
            args.append(base)
        if not low <= len(args) <= high:
            raise ValueError(f"{name}() got the wrong number of values.")
        result = fn(*args)
        return result if outer_power is None else safe_pow(result, outer_power)

    def unary_atom(self):
        sign = -1 if self.accept("-") else 1
        return sign * self.atom()

    def bare_argument(self):
        """'sin 2x' means sin(2x), but 'sin x cos x' means sin(x)*cos(x)."""
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise LimitError("That expression is nested too deeply.")
        sign = -1 if self.accept("-") else 1
        value = self.power()
        while self.starts_operand() and self.peek()[0] == "name" and self.peek()[1].lower() not in FUNCTIONS:
            value = value * self.power()
        self.depth -= 1
        return sign * value


def parse_expression(text: str) -> sp.Expr:
    if len(text) > MAX_LENGTH:
        raise LimitError(f"Expressions are limited to {MAX_LENGTH} characters.")
    return _Parser(normalize_unicode(text).strip()).parse()


def split_top_level(text: str, sep: str = ",") -> list[str]:
    parts, depth, start = [], 0, 0
    for i, ch in enumerate(text):
        depth += (ch in "([") - (ch in ")]")
        if ch == sep and depth == 0:
            parts.append(text[start:i])
            start = i + 1
    parts.append(text[start:])
    return [p.strip() for p in parts if p.strip()]


def parse_matrix(text: str) -> sp.Matrix:
    """Accepts [[1,2],[3,4]], [1 2; 3 4] and [1,2,3] (a column vector)."""
    body = normalize_unicode(text).strip()
    if not (body.startswith("[") and body.endswith("]")):
        raise ValueError("Write matrices like [[1,2],[3,4]].")
    body = body[1:-1].strip()
    if body.startswith("["):
        rows = [split_top_level(r[1:-1]) for r in split_top_level(body)]
    elif ";" in body:
        rows = [split_top_level(r) if "," in r else r.split() for r in body.split(";")]
    else:
        rows = [[x] for x in (split_top_level(body) if "," in body else body.split())]
    if not rows or not rows[0] or len({len(r) for r in rows}) != 1:
        raise ValueError("Every row of a matrix needs the same number of entries.")
    if len(rows) > 8 or len(rows[0]) > 8:
        raise ValueError("Matrices up to 8x8 are supported.")
    return sp.Matrix([[parse_expression(x) for x in r] for r in rows])
