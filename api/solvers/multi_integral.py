"""Double and triple integrals, worked from the inside out."""
import itertools
from functools import lru_cache

import mpmath
import sympy as sp
from sympy.integrals.quadrature import gauss_legendre

from api.solvers.calculus import parse_math_expression
from api.solvers.formatting import format_number
from api.solvers.parser import parse_expression

MAX_VARIABLES = 3


@lru_cache(maxsize=8)
def _nodes(n: int) -> list[tuple]:
    xs, ws = gauss_legendre(n, 18)
    return [((1 + mpmath.mpf(str(x))) / 2, mpmath.mpf(str(w)) / 2) for x, w in zip(xs, ws)]


def _on_unit_cube(expr, levels):
    """levels is outermost first. Each range is mapped to [0, 1], so bounds may depend on outer variables."""
    units = [sp.Dummy(f"u{i}") for i in range(len(levels))]
    subs, scale = {}, sp.Integer(1)
    for i, (unit, (var, low, high)) in enumerate(zip(units, levels)):
        low, high = low.subs(subs), high.subs(subs)
        # Skew each axis differently, or divergent integrands with a symmetry cancel to a convincing 0
        skew = sp.Rational(3 + 2 * i, 11)
        subs[var] = low + (high - low) * (unit + skew * unit * (1 - unit))
        scale *= (high - low) * (1 + skew * (1 - 2 * unit))
    return sp.lambdify(units, expr.subs(subs) * scale, "mpmath")


def _quadrature(expr, levels, n: int):
    f, total = _on_unit_cube(expr, levels), mpmath.mpf(0)
    for combo in itertools.product(_nodes(n), repeat=len(levels)):
        weight = mpmath.mpf(1)
        for _, w in combo:
            weight *= w
        total += weight * f(*(x for x, _ in combo))
    return total


def _numeric(expr, levels) -> tuple[complex, float] | None:
    """(value, how far apart two different grids are), or None if it can't be evaluated."""
    if expr.free_symbols - {v for v, _, _ in levels} or any(b.has(sp.oo, -sp.oo) for _, *bs in levels for b in bs):
        return None
    sizes = (10, 15) if len(levels) == 2 else (7, 10)
    try:
        a, b = (complex(_quadrature(expr, levels, n)) for n in sizes)
    except Exception:
        return None
    return b, abs(a - b) / max(1, abs(b))


def _adaptive(expr, levels) -> float | None:
    """Tanh-sinh handles infinite slopes and corners at the edges, such as a hemisphere's rim."""
    f = _on_unit_cube(expr, levels)
    try:
        a, b = (complex(mpmath.quad(f, [0, 1], [0, 1], maxdegree=d)) for d in (4, 5))
    except Exception:
        return None
    return b.real if abs(b.imag) < 1e-8 and abs(a - b) < 1e-7 * max(1, abs(b)) else None


def _tidy(expr):
    return sp.simplify(expr) if expr.count_ops() < 60 else expr


def solve_multiple_integral(expression: str, integrals: list[tuple]) -> tuple[str | int | float, list[str]]:
    """integrals is [(variable, lower, upper), ...], innermost first. Returns (result, steps)."""
    names = [name for name, _, _ in integrals]
    if not 2 <= len(names) <= MAX_VARIABLES:
        raise ValueError("Double and triple integrals are supported.")
    if len(set(names)) != len(names):
        raise ValueError("Each integral needs its own variable.")
    if any(not isinstance(parse_expression(name), sp.Symbol) for name in names):
        raise ValueError("Integration variables must be letters such as x and y (e and i are constants).")
    bounds_given = [b is not None for _, low, high in integrals for b in (low, high)]
    if any(bounds_given) and not all(bounds_given):
        raise ValueError("Give bounds for every variable, or for none of them.")

    real = {sp.Symbol(name): sp.Symbol(name, real=True) for name in names}
    expr = parse_math_expression(expression).subs(real)
    if expr.has(sp.zoo, sp.nan):
        raise ValueError("The expression divides by zero.")
    variables = [real[sp.Symbol(name)] for name in names]
    if not any(bounds_given):
        return _indefinite(expr, variables)

    levels = []
    for i, (name, low, high) in enumerate(integrals):
        low, high = (parse_expression(str(b)).subs(real) for b in (low, high))
        if any(b.has(sp.zoo, sp.nan) for b in (low, high)):
            raise ValueError("A bound divides by zero.")
        if (low.free_symbols | high.free_symbols) - set(variables[i + 1:]):
            raise ValueError(f"The bounds for {name} can only use numbers and the variables integrated after it.")
        levels.append((variables[i], low, high))

    steps = [f"Integrate {expr} in the order {' '.join('d' + n for n in names)} (inside first)"]
    expected, gap = _numeric(expr, levels[::-1]) or (None, 1)
    value = expr
    for var, low, high in levels:
        value = sp.integrate(value, (var, low, high))
        if value.has(sp.zoo, sp.nan, sp.AccumBounds) or value in (sp.oo, -sp.oo):
            raise ValueError("The integral diverges (it has no finite value).")
        if value.has(sp.Integral, sp.oo, -sp.oo):
            break
        value = _tidy(value)
        if value.free_symbols & set(variables) and not value.has(sp.Piecewise) and len(str(value)) < 200:
            steps.append(f"∫ d{var} from {low} to {high}: {value}")

    solved = not value.has(sp.Integral, sp.oo, -sp.oo)
    if solved and value.is_number and expected is not None:
        # Never show a closed form that disagrees with direct numerical integration: SymPy can step
        # over a pole and return a finite value. Corners and integrable singularities only match roughly.
        tolerance = 1e-6 if gap < 1e-9 else 0.1
        solved = abs(complex(sp.N(value)) - expected) < tolerance * max(0.1, abs(expected))
    if solved and value.is_number:
        if abs(complex(sp.N(value)).imag) > 1e-9:
            raise ValueError("The function is not real-valued on that whole region.")
        result = format_number(value if value.is_real else sp.re(value))
    elif solved:
        result = str(value)
    elif gap < 1e-9 and abs(expected.imag) < 1e-9:
        steps = [steps[0], "No closed form found, so it was integrated numerically."]
        result = f"approximately {expected.real:.10g}"
    else:
        # A wild disagreement between plain grids means it diverges, so don't try harder
        value = _adaptive(expr, levels[::-1]) if gap < 0.05 and len(levels) == 2 else None
        if value is None:
            raise ValueError("It diverges or could not be computed reliably.")
        steps = [steps[0], "No closed form found, so it was integrated numerically."]
        result = f"approximately {value:.7g}"
    return result, steps + [f"Integral value: {result}"]


def _indefinite(expr, variables):
    steps = [f"Integrate {expr} in the order {' '.join(f'd{v}' for v in variables)} (inside first)"]
    value = expr
    for var in variables:
        value = sp.integrate(value, var)
        if isinstance(value, sp.Piecewise) and not any(var in cond.free_symbols for _, cond in value.args):
            value = value.args[0][0]
        if value.has(sp.Integral, sp.Piecewise):
            raise ValueError("No closed-form antiderivative was found for this function.")
        steps.append(f"∫ d{var}: {value}")
    # Check by differentiating back, on the side where logarithms are real
    back = expr - sp.diff(value, *variables)
    for at in (sp.Rational(13, 10), sp.Rational(27, 10)):
        point = {s: at + sp.Rational(i, 7) for i, s in enumerate(sorted(expr.free_symbols | set(variables), key=str))}
        gap = sp.N(back.subs(point))
        if gap.is_finite and abs(complex(gap)) > 1e-8 * max(1, abs(complex(sp.N(expr.subs(point))))):
            raise ValueError("No closed-form antiderivative was found for this function.")
    # Integrating over x leaves an unknown function of everything else
    names = [str(v) for v in variables]
    unknowns = [
        f"{f}({', '.join(sorted(n for n in names if n != skipped))})" for f, skipped in zip("FGH", reversed(names))
    ]
    result = f"{value} + {' + '.join(unknowns)}"
    return result, steps + [f"{', '.join(u[0] for u in unknowns)} are arbitrary functions (the '+ C' of this problem)."]
