"""Recognizes clearly-worded problems without calling the model.

Returns None for anything it isn't sure about, which then goes to Claude.
Raises LimitError for problems that are too big to attempt.
"""
import re

from api import schemas
from api.solvers.parser import LimitError, normalize_unicode, parse_expression, split_top_level, strip_thousands

VAR = r"[a-z]"
NUM = r"-?\d+(?:\.\d+)?"
MATRIX = r"\[.*\]"

WORD_NUMBERS = {
    word: str(n) for n, word in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
        "sixteen seventeen eighteen nineteen twenty".split()
    )
}

WORDS = [
    (r"\bsquare root of\b", " sqrt "), (r"\bcube root of\b", " cbrt "),
    (r"\bplus\b", "+"), (r"\bminus\b", "-"), (r"\b(?:times|multiplied by)\b", "*"),
    (r"\bdivided by\b", "/"), (r"\b(?:raised )?to the power (?:of )?", "^"),
    (r"\bsquared\b", "^2"), (r"\bcubed\b", "^3"), (r"\bmodulo\b", " mod "),
    (r"\s*\bpercent\b", "%"), (r"\bequals\b", "="), (r"\bis equal to\b", "="),
    (r"\bfactorial of (\d+)", r"\1!"), (r"(\d+) factorial\b", r"\1!"),
    (r"\b(\d+)\s*c\s*(\d+)\b", r"ncr(\1,\2)"), (r"\b(\d+)\s*p\s*(\d+)\b", r"npr(\1,\2)"),
    (r"\b(\d+) choose (\d+)\b", r"ncr(\1,\2)"),
    (r"\blog base (\d+) of\b", r"log_\1 "), (r"\babsolute value of (\S+)", r"abs(\1)"),
    (r"\b(?:natural log|ln) of\b", "ln "), (r"\b(sin|cos|tan|log)(?:ine|gent)? of\b", r"\1 "),
    (r"\bnegative (?=[\da-z(])", "-"), (r"\binfinity\b|\binfinite\b", "infinity"),
    (r"(?<=\d)\s*x\s*(?=\d)", "*"),
]

LEADS = re.compile(
    r"^(?:(?:hey|hi|hello|please|can you|could you|would you|help me|i need you to|i want to|"
    r"what(?:'s| is| are)|whats|calculate|compute|evaluate|find|determine|get|work out|give me|"
    r"tell me|how much is|how do i|i need|a|show me|the value of|the)\b[\s,:]*)+",
)


SUPERSCRIPTS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")
SUBSCRIPTS = str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789")


def _integral_signs(text: str) -> str:
    for sign, count in (("∬", 2), ("∭", 3), (r"\\iiint", 3), (r"\\iint", 2)):
        text = re.sub(sign + r"(?![a-zA-Z])", r" \\int " * count, text)
    return re.sub(
        r"∫\s*([₀-₉]+)([⁰¹²³⁴-⁹]+)",
        lambda m: f"∫_({m[1].translate(SUBSCRIPTS)})^({m[2].translate(SUPERSCRIPTS)}) ", text,
    )


def _clean(message: str) -> str:
    text = _integral_signs(message)
    text = strip_thousands(normalize_unicode(text)).strip()
    text = re.sub(r"\\left|\\right|\\displaystyle|\\limits|\$", "", text)
    text = re.sub(r"\\d?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}", r"((\1)/(\2))", text)
    text = re.sub(r"\\sqrt\s*\{([^{}]*)\}", r"sqrt(\1)", text)
    text = re.sub(r"\\to\b|\\rightarrow\b", "->", text)
    text = re.sub(r"\\(?:cdot|times)", "*", text)
    text = re.sub(r"\\leq?(?![a-zA-Z])", "<=", text)
    text = re.sub(r"\\[,;:! ]|\\q?quad(?![a-zA-Z])", " ", text)
    text = re.sub(r"\\(sin|cos|tan|ln|log|pi|int|lim|infty|theta|phi)(?![a-zA-Z])", r" \1 ", text)
    text = re.sub(r"[ \t]+", " ", text.replace("{", "(").replace("}", ")"))
    text = text.lower().strip()
    text = re.sub(r"(?:[\s?.,;:]|\bplease|\bthanks|\bthank you)+$", "", text)
    text = LEADS.sub("", text)
    text = re.sub(rf"^volume (?:under|below) (?:the )?(?:surface |graph of )?(?:z\s*=\s*|f\({VAR}\s*,\s*{VAR}\)\s*=\s*)?",
                  "double integral of ", text)
    return text.strip()


def _words(text: str) -> str:
    text = re.sub(rf"\b(?:{'|'.join(WORD_NUMBERS)})\b", lambda m: WORD_NUMBERS[m.group()], text)
    for pattern, replacement in WORDS:
        text = re.sub(pattern, replacement, text)
    text = re.sub(r"\b(\d+) (\d+/\d+)(?![\d/])", r"(\1+\2)", text)  # mixed numbers
    text = text.replace("==", "=")
    text = re.sub(r"\s*=\s*$", "", text)  # "2 + 2 ="
    return text.strip()


def _parses(text: str):
    try:
        return parse_expression(text)
    except LimitError:
        raise
    except (ValueError, RecursionError, ArithmeticError, TypeError):
        return None


def _result(problem_type: str, **fields) -> schemas.ClassificationResult:
    return schemas.ClassificationResult(
        problem_type=problem_type, confidence=1.0, needs_clarification=False, **fields
    )


def _variable(expr, fallback="x") -> str:
    names = sorted(s.name for s in expr.free_symbols)
    return names[0] if len(names) == 1 else (fallback if fallback in names or not names else names[0])


def _strip_function_name(text: str) -> str:
    return re.sub(rf"^(?:y|{VAR}\({VAR}\))\s*=\s*", "", text.strip())


def _derivative(text: str):
    ordinals = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5}
    order, variable, point = 1, None, None
    m = re.match(
        rf"(?:(first|second|third|fourth|fifth|\d+(?:st|nd|rd|th)) )?derivative (?:of )?(.+)$", text
    )
    if m:
        order = ordinals.get(m[1]) or (int(re.match(r"\d+", m[1])[0]) if m[1] else 1)
        body = m[2]
    elif m := re.match(rf"d\^?(\d)?\s*(?:{VAR})?\s*/\s*d({VAR})(?:\^?(\d))?\s*(?:of )?(.+)$", text):
        order, variable, body = int(m[1] or 1), m[2], m[4]
        if body.startswith("[") and body.endswith("]"):
            body = body[1:-1]
    elif m := re.match(r"differentiate (.+)$", text):
        body = m[1]
    else:
        return None
    if m := re.match(rf"(.+?),? (?:when|at|for) (?:the point )?({VAR})\s*=\s*(.+)$", body):
        body, variable, point = m[1], m[2], m[3]
    if m := re.match(rf"(.+?) (?:with respect to|wrt|w\.r\.t\.?) ({VAR})$", body):
        body, variable = m[1], m[2]
    body = _strip_function_name(_words(body))
    expr = _parses(body)
    if expr is None or (point and _parses(_words(point)) is None):
        return None
    return _result("derivative", expression=body, variable=variable or _variable(expr), order=order, point=point)


def _integral(text: str):
    m = re.match(r"(?:(?:(?:in)?definite )?integral (?:of )?|integrate |antiderivative of |int |∫)(.+)$", text)
    if not m:
        return None
    body, variable, low, high = m[1].strip(), None, None, None
    if b := re.match(r"_(\([^()]*\)|-?\w+)\s*\^(\([^()]*\)|-?\w+)\s+(.+)$", body):
        low, high, body = b[1], b[2], b[3]
    elif b := re.match(rf"(.+?),? (?:from|between) (?:{VAR}\s*=\s*)?(.+?) (?:to|and) (?:{VAR}\s*=\s*)?(.+)$", body):
        body, low, high = b[1], b[2], b[3]
        # "integrate from 0 to 1 x^2 dx" style has the function last
    elif b := re.match(r"from (\S+) to (\S+) (?:of )?(.+)$", body):
        low, high, body = b[1], b[2], b[3]
    if b := re.match(rf"(.+?) (?:with respect to|wrt) ({VAR})$", body):
        body, variable = b[1], b[2]
    if b := re.match(rf"(.+?)\s*\*?\s*\bd({VAR})$", body) or re.match(rf"(.+?[)\d\s])d({VAR})$", body):
        body, variable = b[1], b[2]
    if high and (b := re.match(rf"(.+?)\s+d({VAR})$", high)):
        high, variable = b[1], b[2]
    body = _strip_function_name(_words(body))
    expr = _parses(body)
    if expr is None:
        return None
    if low is not None:
        low, high = _words(low), _words(high)
        if _parses(low) is None or _parses(high) is None:
            return None
    return _result(
        "integral", expression=body, variable=variable or _variable(expr), lower_bound=low, upper_bound=high
    )


MULTI_HELP = (
    "I need the variables and bounds for that multiple integral. Try something like "
    "'double integral of x*y from x=0 to 1 and y=0 to 2'."
)
IVAR = r"(?:theta|phi|[a-z])"
SIGN = r"(?:∫|\bint\b|\bint(?=_)|\bintegral(?: of)?\b|\bintegrate\b)"
DIFFERENTIAL = rf"d ?({IVAR})(?![a-z])"
RANGE_WORDS = r"(?:goes|going|ranges|ranging|varies|varying|runs|running|is|lies)"


def integral_degree(message: str) -> int:
    """How many integrals a message asks for if more than one, else 0."""
    text = _clean(message)
    if not re.search(rf"{SIGN}|\bintegra", text):
        return 0
    stated = re.search(r"\b(double|triple)(?:[ -]+(?:definite|indefinite))? integra|\b(doubly|triply)\b", text)
    if stated:
        return 3 if (stated[1] or stated[2]).startswith("tri") else 2
    # "integral of" counts once, so 'integral of integral of' is two
    signs = len(re.findall(SIGN, text))
    spaced = re.sub(rf"(?<=[a-z0-9])(?=d{IVAR}\b)", " ", re.sub(r"(d[a-z])(?=d[a-z]\b)", r"\1 ", text))
    differentials = len(re.findall(rf"(?<![a-z/])d ?{IVAR}\b(?!\s*/)", spaced))
    ranges = set(re.findall(rf"\b({IVAR})\s*(?:=|{RANGE_WORDS}|from|between|in\b)[^=]*?\b(?:to|and)\b", text))
    ranges |= set(re.findall(rf"<=?\s*({IVAR})\s*<", text))
    degree = max(signs, differentials, len(ranges))
    if degree < 2 and re.search(r"\b(?:iterated|multiple) integra", text):
        degree = 2
    return degree if degree > 1 else 0


def _balanced(text: str) -> int:
    """Index just past the bracket that closes text[0]."""
    depth = 0
    for i, ch in enumerate(text):
        depth += (ch in "([") - (ch in ")]")
        if depth == 0:
            return i + 1
    return -1


def _split_differentials(text: str) -> tuple[str, list[str]]:
    """'x*y dx dy' -> ('x*y', ['x', 'y'])"""
    found: list[str] = []
    while m := re.search(rf"(?:^|(?<=[^a-z])|(?<=d[a-z])|(?<=dtheta)){DIFFERENTIAL}[\s*]*$", text):
        found.insert(0, m[1])
        text = text[: m.start()].rstrip(" *")
    return text, found


def _take_bound(text: str) -> tuple[str | None, str]:
    text = text.lstrip()
    if text.startswith("("):
        end = _balanced(text)
        return (text[1 : end - 1], text[end:]) if end > 0 else (None, text)
    m = re.match(r"-?[a-z0-9.]+", text)
    return (m[0], text[m.end():]) if m else (None, text)


def _nested(text: str):
    """'int_0^1 int_0^x f dy dx' -> (f, [bounds outermost first], [differentials innermost first])"""
    text = text.strip()
    if text[:1] in ("(", "[") and re.match(SIGN, text[1:].lstrip()):
        end = _balanced(text)
        tail, outer = _split_differentials(text[end:].strip()) if end > 0 else ("?", [])
        inner = _nested(text[1 : end - 1]) if not tail else None
        return inner and (inner[0], inner[1], inner[2] + outer)
    m = re.match(SIGN, text)
    if not m:
        body, differentials = _split_differentials(text)
        return body, [], differentials
    rest, low, high = text[m.end():].lstrip(), None, None
    if rest.startswith("_"):
        low, rest = _take_bound(rest[1:])
        rest = rest.lstrip()
        if low is None or not rest.startswith("^"):
            return None
        high, rest = _take_bound(rest[1:])
        if high is None:
            return None
    elif b := re.match(r"from (\S+) to (\S+) (?:of )?", rest):
        low, high, rest = b[1], b[2], rest[b.end():]
    inner = _nested(rest)
    return inner and (inner[0], [(low, high), *inner[1]], inner[2])


def _region(text: str):
    """'x=0 to 1 and 0<=y<=x' -> [(variable or None, low, high), ...] or None."""
    text = re.sub(r"^(?:the )?(?:region|rectangle|square|box|domain|area)?\s*(?:r|d)?\s*"
                  r"(?:(?:=|:|where|given by|defined by|bounded by|with)\s*)?(?=\S)", "", text.strip()) \
        if re.match(r"(?:the )?(?:region|rectangle|square|box|domain|area)\b", text.strip()) else text.strip()
    text = re.sub(r"\s*\]\s*(?:x|\*|×|by)\s*\[", "], [", text)
    text = re.sub(r"\bbetween (\S+) and (\S+)", r"from \1 to \2", text)
    text = re.sub(rf"\bto ({IVAR})\s*=(?!=)", "to ", text)
    text = re.sub(rf"\bfrom ({IVAR})\s*=(?!=)", r"\1 =", text)
    text = re.sub(rf"\s+(?=d?{IVAR}\s*(?:=|{RANGE_WORDS}\b|from\b|in\b))", ", ", text)
    text = re.sub(r"\b(?:and|then|where|with|for|while)\b", ",", text.replace(";", ","))
    specs = []
    for part in split_top_level(text):
        part = part.strip()
        if m := re.match(rf"d?({IVAR})\s*(?:=|{RANGE_WORDS})?\s*(?:from )?(.+?)\s*(?:\bto\b|\.\.+)\s*(.+)$", part):
            specs.append((m[1], m[2], m[3]))
        elif m := re.match(rf"([^<]+?)\s*<=?\s*({IVAR})\s*<=?\s*([^<]+)$", part):
            specs.append((m[2], m[1], m[3]))
        elif m := re.match(rf"(?:({IVAR}) (?:is )?(?:in|on) )?\[([^,\[\]]+),([^,\[\]]+)\]$", part):
            specs.append((m[1], m[2], m[3]))
        elif m := re.match(r"(?:from )?(\S+) to (\S+)$", part):
            specs.append((None, m[1], m[2]))
        else:
            return None
    return specs


def _order_levels(levels: list[tuple]) -> list[tuple]:
    """Innermost first: a variable goes before every variable its bounds mention."""
    ordered, remaining = [], list(levels)
    while remaining:
        for level in remaining:
            used = {s.name for other in remaining if other is not level for b in other[1:]
                    for s in parse_expression(b).free_symbols}
            if level[0] not in used:
                break
        else:
            raise LimitError("Those bounds depend on each other, so there is no order to integrate in.")
        ordered.append(level)
        remaining.remove(level)
    return ordered


def _multiple_result(body: str, levels: list[tuple]):
    return _result("integral", expression=body, variable=levels[0][0], integrals=[
        schemas.IntegralLevel(variable=v, lower_bound=low, upper_bound=high) for v, low, high in levels
    ])


def _multiple_integral(text: str):
    degree = integral_degree(text)
    if re.search(r"\bsurface\b|\bline integral|\bpolar\b|\bcylindrical\b|\bspherical\b", text):
        return None
    text = re.sub(r"^(?:solve|do) (?:the |this )?", "", text)
    text = re.sub(r"^(?:definite |indefinite )?(?:double|triple|iterated|multiple)[ -]+(?:definite |indefinite )?"
                  r"integral(?: of)?:?\s*", "", text)
    text = re.sub(r"^(?:doubly|triply) integrate ", "", text)
    region, differentials, bounds = None, [], []
    # 'x*y dx from 0 to 1 dy from 0 to 2'
    if m := re.match(rf"(.*?)\s*\b(d{IVAR} (?:from|=) (?!{IVAR}\s*=).+)$", text):
        text, region = m[1], m[2]
    elif m := re.match(rf"([^,]+),\s*({IVAR} (?:from|between|{RANGE_WORDS}|in) .+)$", text):
        text, region = m[1], m[2]
    elif (m := re.match(r"(.+?)(?:,|\s)+(?:over|where|for|with|from|on|when|as|between|bounded by)\s+(.+)$", text)) \
            and not re.match(rf"{SIGN}$", m[1]):
        text, region = m[1], m[2]
        # 'from' belongs to the first range
        if text and re.search(r"\sbetween\s+$", " " + m[0][len(m[1]) : m.start(2)]):
            region = "between " + region
    elif (m := re.match(r"([^,]+),\s*(.*(?:<|=| in | to ).*)$", text)):
        text, region = m[1], m[2]
    region = re.sub(r"^(?:where|for|with|from|over)\s+", "", region.strip()) if region else None

    nested = _nested(text)
    if nested is None:
        return None
    body, bounds, differentials = nested
    body = _strip_function_name(_words(body)) or "1"
    expr = _parses(body)
    if expr is None:
        return None
    # dA and dV name a region, not a variable
    area = len(differentials) == 1 and differentials[0] in ("a", "v")
    if area:
        differentials = []
    names = sorted(s.name for s in expr.free_symbols)

    if any(low is not None for low, _ in bounds):
        if region or len(bounds) != degree:
            return None
        if len(differentials) != len(bounds):
            raise LimitError(MULTI_HELP)
        levels = [(v, *pair) for v, pair in zip(differentials, reversed(bounds))]
        if any(low is None for _, low, _ in levels):
            return None
    elif region:
        specs = _region(region)
        if not specs:
            return None
        if len(specs) != degree:
            raise LimitError(MULTI_HELP)
        if all(v is None for v, _, _ in specs):
            # Only safe when swapping the variables can't change the answer, or [a,b] x [c,d] says which is which
            wanted = sorted(differentials) if differentials else names
            same = len({(low, high) for _, low, high in specs}) == 1
            if len(wanted) != degree or not (same or "[" in region):
                raise LimitError(MULTI_HELP)
            specs = [(v, low, high) for v, (_, low, high) in zip(wanted, specs)]
        elif any(v is None for v, _, _ in specs):
            raise LimitError(MULTI_HELP)
        if len({v for v, _, _ in specs}) != degree or differentials and set(differentials) != {v for v, _, _ in specs}:
            raise LimitError(MULTI_HELP)
        levels = specs
    else:
        variables = differentials or names
        if area or len(variables) != degree:
            raise LimitError(MULTI_HELP)
        return _multiple_result(body, [(v, None, None) for v in variables])

    levels = [(v, _words(low), _words(high)) for v, low, high in levels]
    if any(_parses(b) is None for level in levels for b in level[1:]):
        return None
    if region:
        if differentials:
            levels.sort(key=lambda level: differentials.index(level[0]))
        levels = _order_levels(levels)
    return _multiple_result(body, levels)


def _limit(text: str):
    to = r"(?:->|→|approaches|goes to|tends to)"
    m = re.match(rf"lim(?:it)? (?:of )?(.+?),? (?:as|when) ({VAR}) ?{to} ?(.+)$", text)
    if m:
        body, variable, point = m[1], m[2], m[3]
    elif m := re.match(rf"lim(?:it)?\s*_?\(?\s*(?:as )?({VAR}) ?{to} ?([^\s()]+)\s*\)?\s*(?:of )?(.+)$", text):
        variable, point, body = m[1], m[2], m[3]
    else:
        return None
    direction = None
    if m := re.match(r"(.+?)(?:\s*\^?\s*([+-])| from the (left|right)(?: side)?)$", point):
        point, direction = m[1], m[2] or ("-" if m[3] == "left" else "+")
    body, point = _words(body), _words(point)
    if _parses(body) is None or _parses(point) is None:
        return None
    return _result("limit", expression=body, variable=variable, point=point, direction=direction)


def _series(text: str):
    m = re.match(
        rf"(?:(?:first )?(\d+) terms of )?(?:the )?(taylor|maclaurin) (?:series|expansion|polynomial) "
        rf"(?:of|for) (.+?)(?: (?:around|about|at|centered at) (?:{VAR}\s*=\s*)?(\S+))?$", text
    )
    if m and _parses(_words(m[3])) is not None and _parses(m[4] or "0") is not None:
        body = _words(m[3])
        return _result(
            "series", expression=body, variable=_variable(_parses(body)), point=m[4] or "0", order=int(m[1] or 5)
        )
    m = re.match(
        rf"(?:sum|summation|sigma) (?:of )?(.+?),? (?:from|for) ({VAR})\s*=\s*(\S+) to (\S+)$", text
    )
    if not m and (f := re.match(rf"(?:sum|summation) from ({VAR})\s*=\s*(\S+) to (\S+) of (.+)$", text)):
        m = {1: f[4], 2: f[1], 3: f[2], 4: f[3]}
    if m and _parses(_words(m[1])) is not None:
        return _result(
            "summation", expression=_words(m[1]), variable=m[2], lower_bound=m[3], upper_bound=m[4]
        )
    return None


def _equations(text: str):
    # Defining a function is not an equation to solve, and f(x) must not become f*x
    if re.search(rf"\b[fgh]\({VAR}\)", text):
        return None
    m = re.match(rf"solve:? (?:the )?(?:equations?|system|inequality|system of equations|for {VAR}(?: in| if| when)?|)"
                 rf"\s*:?\s*(.+)$", text)
    wanted = None
    body = text
    if m:
        body = m[1]
        if w := re.match(rf"solve for ({VAR})\b", text):
            wanted = w[1]
    if w := re.match(rf"(.+?),? (?:solve )?for ({VAR})$", body):
        body, wanted = w[1], w[2]
    elif w := re.match(rf"({VAR}) (?:if|when|given|where) (.+)$", body):
        wanted, body = w[1], w[2]
    body = re.sub(rf",? (?:solve )?for {VAR}(?:,? ?(?:and )?{VAR})+$", "", body)
    body = _words(re.sub(r"^roots of |^zeros of |^zeroes of ", "", body))
    if re.search(r"[<>]", body) and "->" not in body:
        sides = re.split(r"<=|>=|<|>", body)
        if all(_parses(s) is not None for s in sides):
            return _result("inequality", expression=body)
        return None
    if "=" in body and "!=" not in body:
        parts = [p for chunk in re.split(r"\band\b|;|\n", body) for p in split_top_level(chunk)]
        if not all(p.count("=") == 1 and all(_parses(s) is not None for s in p.split("=")) for p in parts):
            return None
        if len(parts) > 1:
            return _result("system", expressions=parts)
        return _result("equation", expression=parts[0], variable=wanted or "x")
    if m or re.match(r"(?:roots|zeros|zeroes) of ", text):
        expr = _parses(body)
        if expr is not None and expr.free_symbols and not expr.is_Symbol:
            return _result("equation", expression=f"{body} = 0", variable=wanted or _variable(expr))
    return None


def _algebra(text: str):
    if m := re.match(r"partial fractions? (?:decomposition )?(?:of )?(.+)$", text):
        operation, body = "partial_fractions", m[1]
    elif m := re.match(r"(factor(?:ize|ise)?|expand|simplify|foil)(?: the expression)?:? (.+)$", text):
        operation = {"foil": "expand"}.get(m[1], "factor" if m[1].startswith("factor") else m[1])
        body = m[2]
    else:
        return None
    body = _words(body)
    expr = _parses(body)
    if expr is None:
        return None
    if operation == "factor" and expr.is_Integer:
        return _result("number_theory", operation="prime_factorization", expressions=[body])
    return _result(operation, expression=body)


MATRIX_OPS = [
    (r"(?:determinant|det)", "determinant"), (r"inverse|invert", "inverse"), (r"transpose", "transpose"),
    (r"eigenvalues?", "eigenvalues"), (r"rank", "rank"), (r"(?:rref|row reduce|row echelon form)", "rref"),
    (r"trace", "trace"), (r"(?:magnitude|norm|length)", "magnitude"),
    (r"cross(?: product)?", "cross"), (r"dot(?: product)?", "dot"),
    (r"multiply|product|times|\*", "multiply"), (r"add|sum|plus|\+", "add"),
    (r"subtract|difference|minus|\[\s*-\s*\]", "subtract"),
]


def _matrix_spans(text: str) -> list[str]:
    spans, depth, start = [], 0, 0
    for i, ch in enumerate(text):
        if ch == "[":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "]" and depth:
            depth -= 1
            if depth == 0:
                spans.append(text[start : i + 1])
    return spans


def _matrix(text: str):
    matrices = _matrix_spans(text)
    if not matrices:
        return None
    words = text
    for m in matrices:
        words = words.replace(m, "[]", 1)
    words = words.replace("[]", "][")
    for pattern, operation in MATRIX_OPS:
        if re.search(pattern if "\\" in pattern else rf"\b(?:{pattern})\b", words):
            if operation in ("multiply", "add", "subtract", "dot", "cross") and len(matrices) != 2:
                continue
            if operation == "subtract" and re.search(r"subtract .* from ", words):
                matrices = matrices[::-1]
            return _result("matrix", operation=operation, expressions=matrices)
    return None


STATS = {
    "mean": "mean", "average": "mean", "median": "median", "mode": "mode", "range": "range",
    "variance": "variance", "standard deviation": "standard_deviation", "std dev": "standard_deviation",
    "stdev": "standard_deviation", "std": "standard_deviation", "minimum": "min", "maximum": "max",
    "min": "min", "max": "max",
}


def _numbers(text: str) -> list[str] | None:
    text = text.strip().strip("[](){}")
    parts = [p for p in re.split(r"\s*,\s*(?:and\s+)?|\s+and\s+|\s+", text) if p]
    return parts if parts and all(re.fullmatch(rf"{NUM}(?:/\d+)?", p) for p in parts) else None


def _statistics(text: str):
    m = re.match(rf"({'|'.join(STATS)})\s*(?:of|for)?\s*(?:the )?(?:numbers|data|data set|set|list|values)?\s*:?\s*(.+)$", text)
    if m and (values := _numbers(m[2])):
        return _result("statistics", operation=STATS[m[1]], expressions=values)
    return None


def _number_theory(text: str):
    m = re.match(r"(gcd|gcf|hcf|lcm|greatest common (?:divisor|factor)|least common multiple|highest common factor)"
                 r"\s*(?:of)?\s*(.+)$", text)
    if m and (values := _numbers(m[2])):
        operation = "lcm" if m[1] in ("lcm", "least common multiple") else "gcd"
        return _result("number_theory", operation=operation, expressions=values)
    if m := re.match(rf"(?:is )?({NUM}) (?:is )?(?:a )?prime(?: number)?$", text):
        return _result("number_theory", operation="is_prime", expressions=[m[1]])
    if m := re.match(r"is (-?\d+) (?:an )?(?:even|odd)(?: or (?:odd|even))?(?: number)?$", text):
        return _result("number_theory", operation="is_even", expressions=[m[1]])
    if m := re.match(r"prime (?:factorization|factors|factorisation) of (\d+)$", text):
        return _result("number_theory", operation="prime_factorization", expressions=[m[1]])
    if m := re.match(r"(?:divisors|factors|all factors|all divisors) of (\d+)$", text):
        return _result("number_theory", operation="divisors", expressions=[m[1]])
    return None


def _arithmetic(text: str):
    patterns = [
        (r"subtract (.+) from (.+)$", "({1})-({0})"),
        (r"(?:difference (?:between|of)) (.+) and (.+)$", "({0})-({1})"),
        (r"multiply (.+) (?:by|and|with) (.+)$", "({0})*({1})"),
        (r"divide (.+) by (.+)$", "({0})/({1})"),
        (r"quotient of (.+) and (.+)$", "({0})/({1})"),
        (r"remainder (?:of|when) (.+?)(?: is)? divided by (.+)$", "mod({0},{1})"),
        (rf"({NUM}) (?:is )?(?:what )(?:%|percent) of ({NUM})$", "({0})/({1})*100"),
        (rf"what (?:%|percent|percentage) of ({NUM}) is ({NUM})$", "({1})/({0})*100"),
        (rf"({NUM}) (?:%|percent) (?:off|off of) \$?({NUM})$", "({1})*(1-({0})/100)"),
        (rf"({NUM})(?:%| percent) (?:off|off of) \$?({NUM})$", "({1})*(1-({0})/100)"),
        (rf"({NUM})(?:%| percent) more than ({NUM})$", "({1})*(1+({0})/100)"),
        (rf"({NUM})(?:%| percent) less than ({NUM})$", "({1})*(1-({0})/100)"),
        (rf"(?:increase) ({NUM}) by ({NUM})(?:%| percent)$", "({0})*(1+({1})/100)"),
        (rf"(?:decrease|reduce) ({NUM}) by ({NUM})(?:%| percent)$", "({0})*(1-({1})/100)"),
        (r"percent(?:age)? (?:change|increase|decrease) from (\S+) to (\S+)$", "(({1})-({0}))/({0})*100"),
        (rf"({NUM}) is ({NUM})(?:%| percent) of what(?: number)?$", "({0})/(({1})/100)"),
        (rf"({NUM})(?:%| percent) of ({NUM})(?:%| percent) of ({NUM})$", "({0})/100*({1})/100*({2})"),
        (r"(.+?)(?:%| percent) of (.+)$", "({0})/100*({1})"),
        (r"half of (.+)$", "({0})/2"), (r"double (.+)$", "2*({0})"), (r"twice (.+)$", "2*({0})"),
        (r"(\d+)(?:st|nd|rd|th) root of (.+)$", "root({1},{0})"),
        (rf"(\d+/\d+) of ({NUM})$", "({0})*({1})"),
    ]
    for pattern, template in patterns:
        if m := re.match(pattern, text):
            body = template.format(*(_words(g) for g in m.groups()))
            expr = _parses(body)
            if expr is not None and not expr.free_symbols:
                return _result("mixed_expression", expression=body)
    if m := re.match(r"(add|sum of|sum|product of|total of) (.+)$", text):
        values = _numbers(m[2])
        if values:
            joiner = "*" if m[1].startswith("product") else "+"
            return _result("mixed_expression", expression=joiner.join(f"({v})" for v in values))
    return None


def _bare(text: str):
    if re.search(rf"\b[fgh]\({VAR}\)", text):
        return None
    body = _words(text)
    expr = _parses(body)
    if expr is None:
        return None
    if not expr.free_symbols:
        return _result("mixed_expression", expression=body)
    # Needs to look like math, so "a" or "x" alone still goes to the model
    if re.search(r"[\d+*/^]", body):
        return _result("simplify", expression=body)
    return None


RULES = (
    _derivative, _integral, _limit, _series, _matrix, _statistics, _number_theory,
    _algebra, _arithmetic, _equations, _bare,
)


def classify(message: str) -> schemas.ClassificationResult | None:
    text = _clean(message)
    if not text or len(text) > 500:
        return None
    if integral_degree(message):
        return _multiple_integral(text)
    for rule in RULES:
        if result := rule(text):
            return result
    return None
