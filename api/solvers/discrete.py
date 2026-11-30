"""Matrices, vectors, statistics and number theory."""
from collections import Counter

import sympy as sp

from api.solvers.formatting import format_number
from api.solvers.parser import parse_expression, parse_matrix


def _show(value: sp.Expr) -> str:
    value = sp.simplify(value)
    return str(format_number(value)) if value.is_number else str(value)


def _matrix_text(m: sp.Matrix) -> str:
    return "[" + ", ".join("[" + ", ".join(str(sp.simplify(x)) for x in m.row(r)) + "]" for r in range(m.rows)) + "]"


def _vector_text(v: sp.Matrix) -> str:
    return "[" + ", ".join(str(sp.simplify(x)) for x in v) + "]"


def solve_matrix(operation: str, texts: list[str]) -> tuple[str, list[str]]:
    matrices = [parse_matrix(t) for t in texts]
    if not matrices:
        raise ValueError("Write matrices like [[1,2],[3,4]].")
    a = matrices[0]
    steps = [f"Matrix {name}: {_matrix_text(m)}" for name, m in zip("ABCDEFGH", matrices)]

    if operation in ("add", "subtract", "multiply", "dot", "cross"):
        if len(matrices) != 2:
            raise ValueError("That operation needs two matrices or vectors.")
        b = matrices[1]
        if operation in ("add", "subtract"):
            if a.shape != b.shape:
                raise ValueError(f"Sizes {a.rows}x{a.cols} and {b.rows}x{b.cols} don't match.")
            return _matrix_text(a + b if operation == "add" else a - b), steps
        if operation == "multiply":
            if a.cols != b.rows:
                raise ValueError(f"Can't multiply {a.rows}x{a.cols} by {b.rows}x{b.cols}.")
            return _matrix_text(a * b), steps
        if a.cols != 1 or b.cols != 1 or a.rows != b.rows:
            raise ValueError("Vectors must have the same length.")
        if operation == "dot":
            return _show((a.T * b)[0]), steps
        if a.rows != 3:
            raise ValueError("Cross products need 3-dimensional vectors.")
        return _vector_text(a.cross(b)), steps

    if operation == "transpose":
        return _matrix_text(a.T), steps
    if operation == "rank":
        return str(a.rank()), steps
    if operation == "rref":
        return _matrix_text(a.rref()[0]), steps
    if operation == "magnitude":
        return _show(sp.sqrt(sum(sp.Abs(x) ** 2 for x in a))), steps
    if a.rows != a.cols:
        raise ValueError("That operation needs a square matrix.")
    if operation == "determinant":
        return _show(a.det()), steps
    if operation == "trace":
        return _show(a.trace()), steps
    if operation == "inverse":
        det = sp.simplify(a.det())
        steps.append(f"Determinant: {det}")
        if det == 0:
            raise ValueError("The determinant is 0, so the matrix has no inverse.")
        return _matrix_text(a.inv()), steps
    if operation == "eigenvalues":
        if a.rows > 4 and not a.is_diagonal():
            raise ValueError("Eigenvalues up to 4x4 are supported.")
        parts = []
        for value, count in a.eigenvals().items():
            text = str(sp.N(value, 8, chop=True)) if value.count_ops() > 12 else str(sp.simplify(value))
            parts.append(text + (f" (multiplicity {count})" if count > 1 else ""))
        return ", ".join(sorted(parts)), steps
    raise ValueError("That matrix operation isn't supported.")


def solve_statistics(operation: str, values: list[str]) -> tuple[str, list[str]]:
    data = sorted((parse_expression(v) for v in values), key=lambda v: float(v))
    if not data:
        raise ValueError("No numbers were given.")
    n = len(data)
    mean = sum(data) / n
    steps = [f"Sorted data: {', '.join(map(str, data))}", f"Count: {n}"]
    if operation in ("mean", "average"):
        return _show(mean), steps + [f"Sum / count = {sum(data)} / {n}"]
    if operation == "median":
        return _show((data[(n - 1) // 2] + data[n // 2]) / 2), steps
    if operation == "mode":
        counts = Counter(data)
        top = max(counts.values())
        if top == 1 and n > 1:
            return "No mode (every value appears once)", steps
        return ", ".join(_show(v) for v, c in counts.items() if c == top), steps
    if operation == "range":
        return _show(data[-1] - data[0]), steps
    if operation in ("min", "max"):
        return _show(data[0] if operation == "min" else data[-1]), steps
    if operation in ("variance", "standard_deviation"):
        squares = sum((v - mean) ** 2 for v in data)
        finish = sp.sqrt if operation == "standard_deviation" else (lambda v: v)
        text = f"{_show(finish(squares / n))} (population)"
        if n > 1:
            text += f"; {_show(finish(squares / (n - 1)))} (sample)"
        return text, steps + [f"Mean: {mean}", f"Sum of squared deviations: {squares}"]
    raise ValueError("That statistic isn't supported.")


def solve_number_theory(operation: str, values: list[str]) -> tuple[str, list[str]]:
    numbers = [parse_expression(v) for v in values]
    if not numbers or not all(n.is_Integer for n in numbers):
        raise ValueError("That needs whole numbers.")
    n = numbers[0]
    steps = [f"Input: {', '.join(map(str, numbers))}"]
    if operation in ("gcd", "lcm"):
        if len(numbers) < 2:
            raise ValueError("That needs at least two numbers.")
        return _show(sp.gcd(numbers) if operation == "gcd" else sp.lcm(numbers)), steps
    if operation == "is_even":
        return f"{n} is {'even' if n % 2 == 0 else 'odd'}", steps
    if abs(n) > 10**40:
        raise ValueError("Numbers up to 40 digits are supported here.")
    if operation == "is_prime":
        if sp.isprime(n):
            return f"Yes, {n} is prime", steps
        if n > 1:
            steps.append(f"Factors: {_factor_text(n)}")
        return f"No, {n} is not prime", steps
    if operation == "prime_factorization":
        if n < 2:
            raise ValueError("Prime factorization needs a whole number above 1.")
        return _factor_text(n), steps
    if operation == "divisors":
        if n < 1 or n > 10**12:
            raise ValueError("Divisors are supported for 1 up to 10^12.")
        return ", ".join(map(str, sp.divisors(n))), steps
    raise ValueError("That operation isn't supported.")


def _factor_text(n) -> str:
    return " * ".join(f"{p}^{k}" if k > 1 else str(p) for p, k in sorted(sp.factorint(n).items()))
