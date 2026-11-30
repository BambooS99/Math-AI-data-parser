import re

from api import schemas
from api.solvers import algebra, arithmetic, calculus, discrete, multi_integral

def _extract_expression(classification: schemas.ClassificationResult) -> str | None:
    if classification.expression and classification.expression.strip():
        return classification.expression.strip()
    if isinstance(classification.normalized_input, str) and classification.normalized_input.strip():
        return classification.normalized_input.strip()
    return None

def _require_expression(classification: schemas.ClassificationResult) -> str:
    expr = _extract_expression(classification)
    if not expr:
        raise ValueError("No mathematical expression was provided.")
    return expr

def _evaluate(c):
    expr = _require_expression(c)
    steps = None
    if re.search(r"(?<!arc)(?<!a)(sin|cos|tan|sec|csc|cot)(?!h)", expr) and not re.search(r"pi|deg|π|°", expr):
        steps = ["Angles are in radians. Write 'degrees' after the angle to use degrees."]
    return calculus.solve_mixed_expression(expr), steps

def _arithmetic(operation):
    def handler(c):
        if not isinstance(c.normalized_input, list) or not c.normalized_input:
            raise ValueError("No numbers were provided.")
        return arithmetic.tidy(operation(c.normalized_input)), None
    return handler

def _derivative(c):
    return calculus.solve_derivative(_require_expression(c), c.variable or "x", c.order, c.point)

def _integral(c):
    if len(c.integrals) > 1:
        levels = [(i.variable, i.lower_bound, i.upper_bound) for i in c.integrals]
        return multi_integral.solve_multiple_integral(_require_expression(c), levels)
    if c.integrals:
        only = c.integrals[0]
        return calculus.solve_integral(_require_expression(c), only.variable, only.lower_bound, only.upper_bound)
    return calculus.solve_integral(_require_expression(c), c.variable or "x", c.lower_bound, c.upper_bound)

def _limit(c):
    if c.point is None:
        raise ValueError("Tell me which value the variable approaches.")
    return calculus.solve_limit(_require_expression(c), c.variable or "x", c.point, c.direction)

def _series(c):
    return calculus.solve_series(_require_expression(c), c.variable or "x", c.point or "0", c.order)

def _summation(c):
    if c.lower_bound is None or c.upper_bound is None:
        raise ValueError("A sum needs a start and an end.")
    return calculus.solve_sum(_require_expression(c), c.variable or "n", c.lower_bound, c.upper_bound)

def _transform(operation):
    return lambda c: algebra.transform(operation, _require_expression(c))

# problem_type -> (solver name, handler returning (result, steps))
SOLVERS = {
    "mixed_expression": ("mixed_expression", _evaluate),
    "addition": ("addition", _arithmetic(arithmetic.add)),
    "subtraction": ("subtraction", _arithmetic(arithmetic.subtract)),
    "multiplication": ("multiplication", _arithmetic(arithmetic.multiplication)),
    "division": ("division", _arithmetic(arithmetic.divide)),
    "derivative": ("calculus_derivative", _derivative),
    "differentiation": ("calculus_derivative", _derivative),
    "integral": ("calculus_integral", _integral),
    "integration": ("calculus_integral", _integral),
    "limit": ("calculus_limit", _limit),
    "series": ("calculus_series", _series),
    "summation": ("calculus_sum", _summation),
    "equation": ("equation", lambda c: algebra.solve_equation(_require_expression(c), c.variable)),
    "system": ("system", lambda c: algebra.solve_system(c.expressions)),
    "inequality": ("inequality", lambda c: algebra.solve_inequality(_require_expression(c))),
    "simplify": ("simplify", _transform("simplify")),
    "factor": ("factor", _transform("factor")),
    "expand": ("expand", _transform("expand")),
    "partial_fractions": ("partial_fractions", _transform("partial_fractions")),
    "matrix": ("matrix", lambda c: discrete.solve_matrix(c.operation or "", c.expressions)),
    "statistics": ("statistics", lambda c: discrete.solve_statistics(c.operation or "", c.expressions)),
    "number_theory": ("number_theory", lambda c: discrete.solve_number_theory(c.operation or "", c.expressions)),
}

"""router function (/router)"""
def route_problem(classification: schemas.ClassificationResult) -> schemas.SolverResult:
    if classification.problem_type not in SOLVERS:
        return schemas.SolverResult(
            solver_used="N/A",
            success=False,
            error_message="I couldn't turn that into a math problem I can solve. Try something like "
            "'solve x^2 - 5x + 6 = 0' or 'integrate sin(x) from 0 to pi'.",
        )

    name, handler = SOLVERS[classification.problem_type]
    try:
        result, steps = handler(classification)
        return schemas.SolverResult(solver_used=name, success=True, result=result, steps=steps)
    except ZeroDivisionError:
        error = "Division by zero is undefined."
    except ValueError as e:
        error = f"I couldn't solve that. {e}"
    # SymPy raises many exception types; none of them should reach the user as a 500
    except Exception as e:
        print(f"solver {name} failed: {type(e).__name__}: {e}")
        error = "I couldn't solve that one. Try rewriting or simplifying it."
    return schemas.SolverResult(solver_used=name, success=False, error_message=error)
