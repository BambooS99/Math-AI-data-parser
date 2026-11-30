import re

import sympy as sp

from api.solvers.formatting import format_number
from api.solvers.parser import parse_expression


def _show(value: sp.Expr) -> str:
    value = sp.simplify(value) if value.count_ops() < 60 else value
    if value.is_number and not value.is_Rational and len(str(value)) > 40:
        return f"≈ {sp.N(value, 10)}"
    if value.is_Integer or (value.is_number and value.is_real is not True):
        return str(value)
    return str(format_number(value)) if value.is_number else str(value)


def _sides(text: str) -> tuple[sp.Expr, sp.Expr]:
    parts = text.split("=")
    if len(parts) > 2:
        raise ValueError("Write one '=' per equation, separating equations with commas.")
    left = parse_expression(parts[0])
    return left, (parse_expression(parts[1]) if len(parts) == 2 else sp.Integer(0))


def _pick_variable(expr: sp.Expr, wanted: str | None) -> sp.Symbol:
    names = sorted(s.name for s in expr.free_symbols)
    if wanted and wanted in names:
        return sp.Symbol(wanted)
    return sp.Symbol(next((n for n in "xyzt" if n in names), names[0]))


def _is_solution(expr, var, candidate) -> bool:
    try:
        return abs(complex(sp.N(expr.subs(var, candidate), 20))) < 1e-8
    except (TypeError, ValueError, OverflowError):
        return False


def _numeric_roots(expr, var) -> list[sp.Float]:
    # Step functions have whole intervals of solutions, so a list of points would be wrong
    if expr.has(sp.floor, sp.ceiling):
        return []
    found: list[sp.Float] = []
    for i in range(-40, 41):
        try:
            root = sp.nsolve(expr, var, sp.Rational(i, 2) + sp.Rational(1, 7), maxsteps=30)
        except Exception:
            continue
        # Newton stalls near repeated roots; prefer the round number if it is exact
        nearby = sp.Rational(round(float(sp.re(root)), 2)).limit_denominator(100)
        if abs(root - nearby) < 0.005 and sp.simplify(expr.subs(var, nearby)) == 0:
            root = sp.Float(nearby)
        if root.is_real and abs(root) <= 20 and _is_solution(expr, var, root) and all(abs(root - r) > 1e-3 for r in found):
            found.append(root)
    return sorted(found)


def _set_text(solution: sp.Set, name: str) -> str | None:
    """Text for a solution set, or None if it is not in a form worth showing."""
    if isinstance(solution, sp.FiniteSet):
        return " or ".join(f"{name} = {_show(s)}" for s in solution)
    if isinstance(solution, sp.ImageSet) and len(solution.lamda.variables) == 1:
        n = solution.lamda.variables[0]
        body = sp.expand(solution.lamda.expr.subs(n, sp.Symbol("n")))
        return f"{name} = {body}"
    if isinstance(solution, sp.Union):
        parts = [_set_text(s, name) for s in solution.args]
        return None if None in parts else " or ".join(parts)
    return None


def solve_equation(text: str, variable: str | None = None) -> tuple[str, list[str]]:
    left, right = _sides(text)
    expr = left - right
    steps = [f"Equation: {left} = {right}"]
    if expr.has(sp.zoo, sp.nan):
        raise ValueError("The equation divides by zero.")
    # 0x = 5 loses its variable while parsing, so look at the text as well
    unknowns = left.free_symbols | right.free_symbols or re.search(r"(?<![a-z])[xyz](?![a-z])", text)
    if unknowns and not expr.free_symbols:
        # The variable cancelled out
        return ("True for every value" if expr == 0 else "No solution"), steps
    if not expr.free_symbols:
        return ("True: both sides are equal" if sp.simplify(expr) == 0 else "False: the sides are not equal"), steps

    var = _pick_variable(expr, variable)
    if sp.simplify(expr) == 0:
        return f"True for every {var} where both sides are defined", steps
    steps.append(f"Move everything to one side: {sp.expand(expr) if expr.is_polynomial() else expr} = 0")

    if len(expr.free_symbols) > 1:
        solutions = sp.solve(expr, var)
        if not solutions:
            raise ValueError(f"It could not be solved for {var}.")
        return " or ".join(f"{var} = {sp.simplify(s)}" for s in solutions), steps

    if expr.is_polynomial(var):
        poly = sp.Poly(expr, var)
        if poly.degree() > 50:
            raise ValueError("Polynomial equations up to degree 50 are supported.")
        if poly.degree() == 2:
            steps.append(f"Discriminant: b^2 - 4ac = {poly.discriminant()}")
        factored = sp.factor(expr)
        if factored.is_Mul or factored.is_Pow:
            steps.append(f"Factor: {factored} = 0")
        roots = sp.roots(poly)
        exact = sum(roots.values()) == poly.degree() and all(r.count_ops() <= 25 for r in roots)
        if exact:
            ordered = sorted(roots, key=lambda r: (round(float(sp.re(sp.N(r))), 9), float(sp.im(sp.N(r)))))
            parts = [
                f"{var} = {_show(r)}" + (f" (multiplicity {roots[r]})" if roots[r] > 1 else "")
                for r in ordered
            ]
            if all(abs(sp.im(sp.N(r))) > 1e-12 for r in ordered):
                steps.append("There are no real solutions, only complex ones.")
            return " or ".join(parts), steps
        numeric = [sp.N(r, 10) for r in poly.nroots(n=15, maxsteps=200)]
        real = [r for r in numeric if abs(sp.im(r)) < 1e-9]
        shown = [sp.re(r) for r in real] or numeric
        steps.append("The exact roots are unwieldy, so they were found numerically.")
        if len(real) < len(numeric) and real:
            steps.append(f"{len(numeric) - len(real)} complex roots not shown.")
        return " or ".join(f"{var} ≈ {r}" for r in shown), steps

    real_var = sp.Symbol(var.name, real=True)
    real_expr = expr.subs(var, real_var)
    try:
        solution = sp.solveset(real_expr, real_var, sp.S.Reals)
    except Exception:
        solution = None
    if solution == sp.S.EmptySet:
        return "No real solutions", steps
    if isinstance(solution, sp.FiniteSet):
        good = [s for s in solution if _is_solution(real_expr, real_var, s)]
        if good:
            return " or ".join(f"{var} = {_show(s)}" for s in good), steps
    elif solution is not None:
        shown = _set_text(solution, var.name)
        if shown:
            steps.append("n can be any integer.")
            return f"{shown}  (n any integer)", steps
    try:
        candidates = [s for s in sp.solve(real_expr, real_var) if _is_solution(real_expr, real_var, s)]
    except Exception:
        candidates = []
    periodic = real_expr.has(sp.sin, sp.cos, sp.tan, sp.sec, sp.csc, sp.cot)
    if candidates and not periodic:
        return " or ".join(f"{var} = {_show(s)}" for s in candidates), steps
    roots = _numeric_roots(real_expr, real_var)
    if not roots:
        raise ValueError("No real solution could be found.")
    steps.append("Solved numerically. Solutions outside about -20 to 20 may not be listed.")
    return " or ".join(f"{var} ≈ {float(r):.10g}" for r in roots), steps


def solve_system(equations: list[str], variables: list[str] | None = None) -> tuple[str, list[str]]:
    if len(equations) > 8:
        raise ValueError("Systems of up to 8 equations are supported.")
    exprs = [left - right for left, right in map(_sides, equations)]
    if any(e.has(sp.zoo, sp.nan) for e in exprs):
        raise ValueError("An equation divides by zero.")
    symbols = sorted(set().union(*(e.free_symbols for e in exprs)), key=lambda s: s.name)
    if variables and all(sp.Symbol(v) in symbols for v in variables):
        symbols = [sp.Symbol(v) for v in variables]
    steps = [f"Equation {i}: {e} = 0" for i, e in enumerate(exprs, 1)]
    solutions = sp.solve(exprs, symbols, dict=True)
    if not solutions:
        if all(e.is_polynomial() for e in exprs):
            return "No solution (the equations contradict each other)", steps
        raise ValueError("No solution could be found for that system.")
    free = [s for s in symbols if s not in solutions[0]]
    if free:
        steps.append(f"Infinitely many solutions: {', '.join(map(str, free))} can be anything.")
    text = " or ".join(
        "(" + ", ".join(f"{k} = {_show(v)}" for k, v in sorted(sol.items(), key=lambda kv: kv[0].name)) + ")"
        for sol in solutions
    ) if len(solutions) > 1 else ", ".join(
        f"{k} = {_show(v)}" for k, v in sorted(solutions[0].items(), key=lambda kv: kv[0].name)
    )
    return text + (" (infinitely many solutions)" if free else ""), steps


def solve_inequality(text: str) -> tuple[str, list[str]]:
    parts = re.split(r"(<=|>=|<|>)", text)
    if len(parts) not in (3, 5):
        raise ValueError("Write inequalities like 2x + 1 < 7 or 1 < x < 5.")
    exprs = [parse_expression(p) for p in parts[::2]]
    names = {s.name for e in exprs for s in e.free_symbols}
    relation = {"<": sp.Lt, ">": sp.Gt, "<=": sp.Le, ">=": sp.Ge}
    if len(names) > 1:
        raise ValueError("Inequalities in one variable are supported.")
    if not names:
        truth = all(bool(relation[op](exprs[i], exprs[i + 1])) for i, op in enumerate(parts[1::2]))
        return ("True" if truth else "False"), [f"Compare: {text.strip()}"]
    name = names.pop()
    var = sp.Symbol(name, real=True)
    exprs = [e.subs(sp.Symbol(name), var) for e in exprs]
    solution = sp.S.Reals
    for i, op in enumerate(parts[1::2]):
        rel = relation[op](exprs[i], exprs[i + 1])
        if rel == sp.true:
            continue
        if rel == sp.false:
            solution = sp.S.EmptySet
            break
        solution = solution.intersect(sp.solve_univariate_inequality(rel, var, relational=False))
    period = None
    if any(e.has(sp.sin, sp.cos, sp.tan, sp.sec, sp.csc, sp.cot) for e in exprs):
        periods = [p for e in exprs if e.has(var) for p in [sp.periodicity(e, var)]]
        if None in periods or len(set(periods)) != 1:
            raise ValueError("Trigonometric inequalities of that form aren't supported.")
        period = periods[0]
    result = interval_text(solution, name)
    if period and solution not in (sp.S.EmptySet, sp.S.Reals):
        result += f", repeating every {period}"
    return result, [f"Inequality: {text.strip()}", f"Solve for {name} over the real numbers"]


def interval_text(solution: sp.Set, name: str) -> str:
    if solution == sp.S.EmptySet:
        return "No real solutions"
    if solution == sp.S.Reals:
        return f"All real numbers {name}"
    if isinstance(solution, sp.Union):
        # Sorted left to right, not in SymPy's internal order
        return " or ".join(interval_text(s, name) for s in sorted(solution.args, key=lambda s: float(s.inf)))
    if isinstance(solution, sp.FiniteSet):
        return " or ".join(f"{name} = {s}" for s in solution)
    if isinstance(solution, sp.Interval):
        low, high = solution.start, solution.end
        less, more = "<" if solution.left_open else "<=", "<" if solution.right_open else "<="
        if low == -sp.oo:
            return f"{name} {more} {high}"
        if high == sp.oo:
            return f"{name} {'>' if solution.left_open else '>='} {low}"
        return f"{low} {less} {name} {more} {high}"
    raise ValueError("The solution set is too complicated to display.")


def transform(operation: str, text: str) -> tuple[str, list[str]]:
    expr = parse_expression(text)
    if expr.has(sp.zoo, sp.nan):
        raise ValueError("The expression divides by zero.")
    if operation == "expand":
        # (a+b+c)^200 would otherwise produce tens of thousands of terms
        for p in expr.atoms(sp.Pow):
            if p.exp.is_Integer and p.exp > (60 if len(p.base.args) <= 2 else 12) and p.base.is_Add:
                raise ValueError("That power is too large to expand.")
        result = sp.expand(expr)
    elif operation == "factor":
        result = sp.factor(expr)
        if result == sp.expand(expr) and expr.is_polynomial() and not result.is_Mul:
            return str(result), [f"Start with: {expr}", "It does not factor any further over the rationals."]
    elif operation == "partial_fractions":
        if len(expr.free_symbols) != 1:
            raise ValueError("Partial fractions need exactly one variable.")
        result = sp.apart(expr)
    else:
        # Real variables, so ln(e^x) becomes x and sqrt(x^2) becomes |x|
        result = sp.simplify(expr.subs({s: sp.Symbol(s.name, real=True) for s in expr.free_symbols}))
    return str(result), [f"Start with: {expr}", f"{operation.replace('_', ' ').capitalize()}: {result}"]
