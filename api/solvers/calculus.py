import re

import mpmath
import sympy as sp

from api.solvers.parser import parse_expression
from api.solvers.formatting import format_number


def clean_expression(raw: str) -> str:
    """Strip common equation prefixes like 'y =', 'f(x) =', 'd/dx', etc."""
    return re.sub(
        r"^\s*(?:y\s*=|[a-z]\s*\(\s*[a-z]\s*\)\s*=|d\s*/\s*d[a-z]\b)\s*", "", raw.strip(), flags=re.I
    ).strip()


def parse_math_expression(expr_str: str) -> sp.Expr:
    """Parse a mathematical expression string into a SymPy expression."""
    cleaned = clean_expression(expr_str)
    if not cleaned:
        raise ValueError("Expression cannot be empty.")
    return parse_expression(cleaned)


def _bound(value) -> sp.Expr:
    if isinstance(value, float) and not value.is_integer():
        # The classifier may hand back 3.14159... for pi
        return sp.nsimplify(value, [sp.pi], tolerance=1e-12)
    expr = parse_expression(str(value))
    if expr.free_symbols:
        raise ValueError("Bounds must be numbers.")
    return expr


def _real_variable(expr: sp.Expr, variable: str) -> tuple[sp.Expr, sp.Symbol, str]:
    """Fall back to the only variable present, and treat it as real (so |x| works)."""
    names = {s.name for s in expr.free_symbols}
    # Only when x is the unstated default: 'integrate x dy' really does mean y
    if variable == "x" and variable not in names and len(names) == 1:
        variable = names.pop()
    real = sp.Symbol(variable, real=True)
    return expr.subs(sp.Symbol(variable), real), real, variable


def _check_defined(expr: sp.Expr) -> None:
    if expr.has(sp.zoo, sp.nan):
        raise ValueError("The expression divides by zero.")


def solve_mixed_expression(expression: str) -> int | float | str:
    """Evaluate a numeric expression exactly."""
    expr = parse_math_expression(expression)
    if expr.free_symbols:
        raise ValueError("Mixed arithmetic expressions must not contain variables.")
    if expr.has(sp.zoo, sp.nan, sp.oo, -sp.oo):
        raise ValueError("It must evaluate to a finite real number (is there a division by zero?).")
    result = sp.simplify(expr) if not expr.is_Rational else expr
    # Nested radicals often only simplify with these
    if not result.is_Rational and result.is_algebraic:
        result = sp.sqrtdenest(sp.radsimp(result))
    if result.has(sp.zoo, sp.nan, sp.oo):
        raise ValueError("It must evaluate to a finite real number.")
    return format_number(result, prefer_decimal="." in expression)


def solve_derivative(
    expression: str, variable: str = "x", order: int = 1, point=None
) -> tuple[str, list[str]]:
    """
    Compute the symbolic derivative of an expression with respect to a variable.
    Returns (result_string, steps).
    """
    if not 1 <= order <= 10:
        raise ValueError("Derivatives of order 1 to 10 are supported.")
    expr, var_symbol, variable = _real_variable(parse_math_expression(expression), variable)
    _check_defined(expr)

    steps = [f"Identify the function to differentiate: f({variable}) = {expr}"]
    derivative = expr
    for n in range(1, order + 1):
        derivative = sp.diff(derivative, var_symbol).doit()
        if order > 1:
            derivative = sp.simplify(derivative) if derivative.count_ops() < 80 else derivative
            steps.append(f"Derivative {n}: {derivative}")
    if order == 1:
        steps.append(f"Apply differentiation with respect to {variable}: d/d{variable} [{expr}]")
        steps.append(f"Derivative: {derivative}")
    if derivative.has(sp.Derivative, sp.Subs):
        raise ValueError("That function can't be differentiated here.")
    if point is None:
        return str(derivative), steps

    at = _bound(point)
    if derivative.has(sp.sign) and derivative.subs(var_symbol, at) != sp.limit(derivative, var_symbol, at, "+"):
        raise ValueError(f"The function is not differentiable at {variable} = {at}.")
    value = sp.simplify(derivative.subs(var_symbol, at))
    if value.has(sp.zoo, sp.nan, sp.oo):
        raise ValueError(f"The derivative is undefined at {variable} = {at}.")
    result = format_number(value)
    steps.append(f"Substitute {variable} = {at}: {result}")
    return str(result), steps


def _piecewise_text(expr: sp.Expr) -> str:
    if not isinstance(expr, sp.Piecewise):
        return str(expr)
    parts = [f"{value} otherwise" if cond == sp.true else f"{value} if {cond}" for value, cond in expr.args]
    return "(" + ", ".join(parts) + ")"


def _antiderivative_checks_out(antiderivative, expr, var) -> bool:
    """Differentiate back and compare at sample points, so a wrong answer is never shown."""
    others = {s: sp.Rational(7 + 2 * i, 5) for i, s in enumerate(sorted(expr.free_symbols - {var}, key=str))}
    f, big_f = expr.subs(others), antiderivative.subs(others)
    h = sp.Rational(1, 10**8)
    for point in (sp.Rational(3, 10), sp.Rational(17, 10), sp.Rational(-7, 10), sp.Rational(29, 10)):
        try:
            # Central difference instead of diff(): works for Abs and Piecewise too
            slope = complex(sp.N((big_f.subs(var, point + h) - big_f.subs(var, point - h)) / (2 * h), 30))
            value = complex(sp.N(f.subs(var, point), 30))
        except (TypeError, ValueError, OverflowError):
            continue
        if abs(value.imag) > 1e-9 or value != value or slope != slope:
            continue
        if abs(slope - value) > 1e-5 * max(1, abs(value)):
            return False
    return True


def _numeric_integral(expr, var, low, high) -> float | None:
    f = sp.lambdify(var, expr, "mpmath")
    to_mp = lambda b: mpmath.mpf(str(b)) if b.is_infinite is False else (mpmath.inf if b > 0 else -mpmath.inf)
    try:
        value, error = mpmath.quad(f, [to_mp(sp.N(low, 20)), to_mp(sp.N(high, 20))], error=True)
    except Exception:
        return None
    if not mpmath.isfinite(value) or isinstance(value, mpmath.mpc) and abs(value.imag) > 1e-9:
        return None
    if error > 1e-6 * max(1, abs(value)):
        return None
    return float(value.real)


def solve_integral(
    expression: str,
    variable: str = "x",
    lower_bound: float | int | str | None = None,
    upper_bound: float | int | str | None = None,
) -> tuple[str | int | float, list[str]]:
    """
    Compute the integral (definite or indefinite) of an expression with respect to a variable.
    Returns (result, steps).
    """
    expr, var_symbol, variable = _real_variable(parse_math_expression(expression), variable)
    _check_defined(expr)
    if (lower_bound is None) != (upper_bound is None):
        raise ValueError("A definite integral needs both a lower and an upper bound.")

    antiderivative = sp.integrate(expr, var_symbol)
    if isinstance(antiderivative, sp.Piecewise):
        # x^n has special cases for n; show the general one. |x| has cases in x itself, so keep those.
        if not any(var_symbol in cond.free_symbols for _, cond in antiderivative.args):
            antiderivative = antiderivative.args[0][0]
    elementary = not antiderivative.has(sp.Integral)
    if elementary and not expr.has(sp.log):
        # d/dx ln|u| = u'/u, and ln|u| covers negative u too
        antiderivative = antiderivative.replace(sp.log, lambda u: sp.log(u if u.has(sp.I) else sp.Abs(u)))
    if elementary and not _antiderivative_checks_out(antiderivative, expr, var_symbol):
        elementary = False

    if lower_bound is not None:
        low, high = _bound(lower_bound), _bound(upper_bound)
        steps = [f"Identify the integrand: f({variable}) = {expr}"]
        result = sp.integrate(expr, (var_symbol, low, high))
        if result.has(sp.Integral, sp.nan, sp.zoo) and result not in (sp.nan, sp.zoo):
            value = _numeric_integral(expr, var_symbol, low, high)
            if value is None:
                raise ValueError("It has no closed form and could not be approximated reliably.")
            steps.append("No closed form found, so it was integrated numerically.")
            return f"approximately {value:.10g}", steps
        if result.has(sp.oo, -sp.oo, sp.zoo, sp.nan, sp.AccumBounds):
            raise ValueError("The integral diverges (it has no finite value).")
        if result.is_number and not result.is_real:
            value = complex(sp.N(result))
            if abs(value.imag) > 1e-9:
                raise ValueError("The function is not real-valued on that whole interval.")
        final_val = format_number(sp.simplify(result)) if result.is_number else str(sp.simplify(result))
        if elementary:
            steps.append(f"Find the antiderivative: F({variable}) = {antiderivative}")
            steps.append(f"Apply the Fundamental Theorem of Calculus: F({high}) - F({low})")
        steps.append(f"Definite integral value: {final_val}")
        return final_val, steps

    if not elementary:
        raise ValueError("No closed-form antiderivative was found for this function.")
    result_str = f"{_piecewise_text(antiderivative)} + C"
    steps = [
        f"Identify the integrand: f({variable}) = {expr}",
        f"Compute the indefinite integral: ∫ ({expr}) d{variable}",
        f"Antiderivative: {result_str} (where C is the constant of integration)",
    ]
    return result_str, steps


def solve_limit(expression: str, variable: str, point: str, direction: str | None = None):
    expr, var, variable = _real_variable(parse_math_expression(expression), variable)
    at = _bound(point)
    steps = [f"Find the limit of {expr} as {variable} approaches {at}"]
    if at.is_infinite:
        value = sp.limit(expr, var, at)
    elif direction in ("+", "-"):
        value = sp.limit(expr, var, at, direction)
    else:
        left, right = sp.limit(expr, var, at, "-"), sp.limit(expr, var, at, "+")
        steps += [f"From the left: {left}", f"From the right: {right}"]
        # sqrt(x) at 0 and similar: outside the domain, only one side is real
        if left.is_real is False and right.is_real:
            left = right
        elif right.is_real is False and left.is_real:
            right = left
        if left != right and sp.simplify(left - right) != 0:
            return "The limit does not exist", steps + ["The one-sided limits differ."]
        value = right
    if value.has(sp.AccumBounds, sp.nan):
        return "The limit does not exist", steps + ["The function keeps oscillating."]
    if value.has(sp.Limit):
        raise ValueError("That limit could not be determined.")
    return (str(value) if value.is_infinite or not value.is_number else format_number(value)), steps


def solve_series(expression: str, variable: str, point: str, terms: int):
    if not 1 <= terms <= 12:
        raise ValueError("Series of 1 to 12 terms are supported.")
    expr, var, variable = _real_variable(parse_math_expression(expression), variable)
    at = _bound(point)
    result, n = sp.Integer(0), 0
    derivative = expr
    steps = [f"Expand {expr} around {variable} = {at}"]
    found = 0
    while found < terms and n < 30:
        coefficient = sp.simplify(derivative.subs(var, at) / sp.factorial(n))
        if coefficient.has(sp.zoo, sp.nan, sp.oo):
            raise ValueError("The function is not smooth at that point.")
        if coefficient != 0:
            result += coefficient * (var - at) ** n
            found += 1
        derivative = sp.diff(derivative, var)
        n += 1
        if derivative == 0:
            break
    return str(result), steps + [f"First {found} non-zero terms: {result}"]


def solve_sum(expression: str, variable: str, low, high):
    # Here i and e are index names, not the constants
    if variable in ("i", "e"):
        expression = re.sub(rf"(?<![a-z]){variable}(?![a-z])", "k", expression)
        variable = "k"
    expr = parse_math_expression(expression)
    names = {s.name for s in expr.free_symbols}
    if variable == "x" and variable not in names and len(names) == 1:
        variable = names.pop()
    var = sp.Symbol(variable, integer=True)
    expr = expr.subs(sp.Symbol(variable), var)
    low, high = _bound(low), _bound(high)
    if not low.is_integer or not (high.is_integer or high == sp.oo):
        raise ValueError("Sums need whole-number bounds.")
    if high < low:
        raise ValueError("The upper bound is below the lower bound.")
    if high != sp.oo and high - low <= 1000:
        value = sum((expr.subs(var, k) for k in range(int(low), int(high) + 1)), sp.Integer(0))
    else:
        if high == sp.oo and sp.Sum(expr, (var, low, high)).is_convergent() == sp.false:
            return "The series diverges", [f"Sum {expr} for {variable} from {low} to {high}"]
        value = sp.summation(expr, (var, low, high))
    if value.has(sp.Sum):
        raise ValueError("No closed form was found for that sum.")
    if value.has(sp.zoo, sp.nan):
        raise ValueError("A term in that sum is undefined.")
    value = sp.simplify(value)
    return (format_number(value) if value.is_number else str(value)), [
        f"Sum {expr} for {variable} from {low} to {high}"
    ]
