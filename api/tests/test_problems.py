"""End-to-end checks: the text a user types -> the answer they see."""
import os
import random
import unittest
from unittest.mock import patch

os.environ.setdefault("ANTHROPIC_API_KEY", "test-key-not-real")

import anthropic
import httpx
import mpmath
import sympy as sp

from api import main, schemas
from api.services import worker as worker_module
from api.services.problem_router import SOLVERS, route_problem
from api.services.rule_classifier import classify
from api.services.worker import SolverWorker
from api.solvers.calculus import solve_derivative, solve_integral
from api.solvers.formatting import pretty
from api.solvers.parser import LimitError, parse_expression


def answer(message: str) -> str:
    classification = classify(message)
    assert classification is not None, f"no rule matched {message!r}"
    result = route_problem(classification)
    return pretty(str(result.result)) if result.success else f"ERROR {result.error_message}"


EXACT = {
    # arithmetic
    "1/3 + 1/4": "7/12 ≈ 0.583333333333", "0.1 + 0.2": "0.3", "5!": "120", "15% of 80": "12",
    "subtract 3 from 10": "7", "-2^2": "-4", "2^3^2": "512", "12 ÷ 4 × 3": "9", "7 mod 3": "1",
    "5 choose 2": "10", "1,234 + 5,678": "6912", "3 x 4": "12", "sin(30 degrees)": "0.5",
    "square root of 144": "12", "20% off 50": "40", "ten plus five": "15", "1 2/3 + 1/3": "2",
    "15 is 20% of what": "75", "20% of 50% of 100": "10", "\\frac{1}{2} + \\frac{1}{3}": "5/6 ≈ 0.833333333333",
    "12345678901234567890 + 1": "12345678901234567891", "2^1000": str(2**1000), "5+3=?": "8",
    # equations
    "solve x^2 - 5x + 6 = 0": "x = 2 or x = 3", "Solve: x^2 - 4 = 0": "x = -2 or x = 2",
    "x^2 + 2x + 1 = 0": "x = -1 (multiplicity 2)", "x^2 + 1 = 0": "x = -i or x = i",
    "x = x": "True for every value", "x + 1 = x": "No solution", "0x = 5": "No solution",
    "sqrt(x+3) = x - 3": "x = 6", "sqrt(x) = -1": "No real solutions", "(x^2-1)/(x-1) = 2": "No real solutions",
    "ln(x) + ln(x-1) = ln(2)": "x = 2", "cos(x) = x": "x ≈ 0.7390851332",
    "sin(x) = 0": "x = 2*π*n or x = 2*π*n + π  (n any integer)",
    "solve for y: 2x + 3y = 6": "y = 2 - 2*x/3", "x + y = 10; x - y = 4": "x = 7, y = 3",
    "x + y = 2, x + y = 3": "No solution (the equations contradict each other)",
    # inequalities
    "x^2 < 9": "-3 < x < 3", "x^2 - 4 > 0": "x < -2 or x > 2", "x^2 < 0": "No real solutions",
    "sin(x) > 0": "0 < x < π, repeating every 2*π",
    # algebra
    "factor x^2 - 9": "(x - 3)*(x + 3)", "factor 360": "2^3 * 3^2 * 5", "simplify ln(e^x)": "x",
    "expand (x+1)^3": "x^3 + 3*x^2 + 3*x + 1",
    # calculus
    "second derivative of x^4": "12*x^2", "derivative of x^2 at x = 3": "6", "derivative of sinx": "cos(x)",
    "integrate sin(x) from 0 to pi": "2", "integrate x dy": "x*y + C", "integrate 1/x dx": "ln(abs(x)) + C",
    "integrate x^n dx": "x^(n + 1)/(n + 1) + C", "\\int_{0}^{1} x^2 dx": "1/3 ≈ 0.333333333333",
    "limit of sin(x)/x as x->0": "1", "limit of 1/x as x -> 0": "The limit does not exist",
    "\\lim_{x \\to 0} \\frac{\\sin x}{x}": "1", "lim x->0+ 1/x": "∞",
    "maclaurin series of sin(x)": "x^9/362880 - x^7/5040 + x^5/120 - x^3/6 + x",
    "sum of i from i=1 to 100": "5050", "sum of k from n=1 to 3": "3*k",
    "sum of 1/n from n=1 to infinity": "The series diverges",
    # double and triple integrals
    "double integral of x*y from x=0 to 1 and y=0 to 2": "1", "∫_0^1 ∫_0^2 x*y dx dy": "1",
    "\\int_0^1 \\int_0^2 x y \\,dx\\,dy": "1", "∫₀¹∫₀² xy dxdy": "1", "∫_0^1 (∫_0^2 x*y dx) dy": "1",
    "integrate x*y dx from 0 to 1 dy from 0 to 2": "1", "double integral of x*y over [0,1] x [0,2]": "1",
    "\\int_{0}^{1}\\int_{0}^{x} x y \\, dy \\, dx": "1/8 = 0.125", "integrate x*y from x=0 to 1 and y=0 to x": "1/8 = 0.125",
    "∫∫ (x + y) dA, 0 ≤ x ≤ 1, 0 ≤ y ≤ 2": "3", "volume under z = x*y over [0,1] x [0,2]": "1",
    "∫∫ x*y dx dy": "x^2*y^2/4 + F(x) + G(y)", "\\int_0^{2\\pi} \\int_0^1 r \\, dr \\, d\\theta": "π ≈ 3.14159265359",
    "\\int_{-1}^{1} \\int_{-\\sqrt{1-x^2}}^{\\sqrt{1-x^2}} (x^2+y^2) dy dx": "π/2 ≈ 1.57079632679",
    "\\int_0^1 \\int_y^1 e^{x^2} dx dy": "-1/2 + e/2 ≈ 0.85914091423",
    "double integral of e^(-x^2-y^2) from x=-infinity to infinity and y=-infinity to infinity": "π ≈ 3.14159265359",
    "double integral of 1/sqrt(x*y) from x=0 to 1 and y=0 to 1": "4",
    "double integral of 1/(1-x*y) from x=0 to 1 and y=0 to 1": "approximately 1.644934",
    "triple integral of x*y*z from 0 to 1, 0 to 1, 0 to 1": "1/8 = 0.125",
    "triple integral of 1 from x=0 to 1, y=0 to 1-x, z=0 to 1-x-y": "1/6 ≈ 0.166666666667",
    # matrices, statistics, number theory
    "determinant of [[1,2],[3,4]]": "-2", "inverse of [[1,2],[3,4]]": "[[-2, 1], [3/2, -1/2]]",
    "[[1,2],[3,4]] - [[5,6],[7,8]]": "[[-4, -4], [-4, -4]]", "[1,2,3] cross [4,5,6]": "[-3, 6, -3]",
    "median of 1, 2, 3, 4": "2.5", "mode of 1, 2, 3": "No mode (every value appears once)",
    "gcd of 12 and 18": "6", "is 1 prime": "No, 1 is not prime",
}

REFUSED = {
    "10 / 0": "division by zero", "0/0": "division by zero", "tan(90 degrees)": "division by zero",
    "integrate 1/x from 0 to 1": "diverges", "integrate 1/x from -1 to 1": "diverges",
    "integrate 1/x^2 from -1 to 1": "diverges", "integrate tan(x) from 0 to pi": "diverges",
    "derivative of |x| at x = 0": "not differentiable", "derivative of 1/x at x=0": "undefined",
    "inverse of [[1,2],[2,4]]": "no inverse", "floor(x) = 3": "No real solution could be found",
    "derivative of floor(x)": "can't be differentiated",
    "∫_0^1 ∫_0^x x*y dx dy": "can only use numbers",
    "double integral of 1/x from x=0 to 1 and y=0 to 1": "diverges",
    # Each of these once came back as a believable 0
    "double integral of 1/(x-y) from x=0 to 1 and y=0 to 1": "diverges",
    "double integral of 1/(x+y-1) from x=0 to 1 and y=0 to 1": "diverges",
    "double integral of (x^2-y^2)/(x^2+y^2)^2 from x=0 to 1 and y=0 to 1": "diverges",
}


class TestProblems(unittest.TestCase):
    def test_exact_answers(self):
        for message, expected in EXACT.items():
            with self.subTest(message):
                self.assertEqual(answer(message), expected)

    def test_unanswerable_problems_say_why(self):
        for message, expected in REFUSED.items():
            with self.subTest(message):
                self.assertTrue(answer(message).startswith("ERROR"), answer(message))
                self.assertIn(expected, answer(message))

    def test_tan_x_equals_x_has_one_root_at_zero(self):
        roots = [float(p.split("≈")[1]) for p in answer("tan(x) = x").split(" or ")]
        self.assertEqual(sum(abs(r) < 1 for r in roots), 1)
        self.assertTrue(any(abs(r - 4.493409458) < 1e-6 for r in roots))

    def test_oversized_problems_are_refused_quickly(self):
        for message in ("9^9^9", "9999999!", "10^10^10^10", "e^(10^9)", "10000 choose 5000"):
            with self.subTest(message), self.assertRaises(LimitError):
                classify(message)

    def test_multiple_integrals_without_enough_information_ask_for_it(self):
        for message in ("∬ x*y dA", "double integral of x", "double integral of x^2*y over 0 to 1 and 0 to 2",
                        "double integral of x*y from x=0 to y and y=0 to x", "∫_0^1∫_0^1 x*y"):
            with self.subTest(message), self.assertRaises(LimitError):
                classify(message)

    def test_unclear_messages_go_to_the_model(self):
        for message in ("hello", "", "abc", "plot x^2", "f(x) = x^2", "3 + (4", "2 2", "what is the meaning of life"):
            with self.subTest(message):
                self.assertIsNone(classify(message))


class TestParser(unittest.TestCase):
    def test_code_is_never_executed(self):
        for text in (
            '__import__("os").getcwd()', "().__class__.__bases__", "exec('1')", "eval('1')", "open('x')",
            "lambda: 1", "[x for x in (1,)]", "x.__class__", "os.system('dir')", "1 if 1 else 2", "print(1)",
        ):
            with self.subTest(text), self.assertRaises(ValueError):
                parse_expression(text)

    def test_malformed_input_only_raises_value_error(self):
        rng = random.Random(0)
        pieces = ["1", "x", "y", "+", "-", "*", "/", "^", "(", ")", "!", "%", "|", "sin", "ln", ",", "2.5", "pi", "e", "_"]
        for _ in range(3000):
            text = "".join(rng.choice(pieces) for _ in range(rng.randint(1, 8)))
            try:
                parse_expression(text)
            except ValueError:
                pass

    def test_matches_python_arithmetic(self):
        rng = random.Random(1)
        checked = 0
        while checked < 300:
            text = str(rng.randint(1, 9))
            for _ in range(rng.randint(1, 5)):
                text = rng.choice(["{}{}{}", "({}){}{}"]).format(text, rng.choice("+-*/"), rng.randint(1, 9))
            try:
                expected = eval(text)  # text is built above, not user input
            except ZeroDivisionError:
                continue
            self.assertAlmostEqual(float(parse_expression(text)), expected, places=9, msg=text)
            checked += 1


class TestCalculusNumerically(unittest.TestCase):
    FUNCTIONS = [
        "x^3 - 2x", "sin(x)*cos(x)", "x*e^x", "ln(x)", "1/(x^2+1)", "sqrt(x)", "x^2*ln(x)", "e^(-x)*sin(x)",
        "tan(x)", "x/(x^2+4)", "cos(x)^2", "2^x", "1/(x^2+3x+2)", "asin(x/4)", "sqrt(x^2+1)", "x*sin(x)",
    ]

    def test_derivatives_match_finite_differences(self):
        x = sp.Symbol("x")
        for text in self.FUNCTIONS:
            with self.subTest(text):
                f = parse_expression(text)
                result = parse_expression(solve_derivative(text)[0])
                h = 1e-6
                slope = (sp.N(f.subs(x, 1.3 + h)) - sp.N(f.subs(x, 1.3 - h))) / (2 * h)
                self.assertAlmostEqual(float(sp.N(result.subs(x, 1.3))), float(slope), places=4)

    def test_definite_integrals_match_quadrature(self):
        x = sp.Symbol("x")
        for text in self.FUNCTIONS:
            with self.subTest(text):
                value, _ = solve_integral(text, "x", "0.5", "1.4")
                shown = float(str(value).replace("=", "≈").split("≈")[-1].replace("approximately", ""))
                f = sp.lambdify(x, parse_expression(text), "mpmath")
                self.assertAlmostEqual(shown, float(mpmath.quad(f, [0.5, 1.4])), places=7)


class TestWorker(unittest.TestCase):
    def test_hanging_problem_is_killed_and_the_next_one_works(self):
        worker = SolverWorker()
        self.addCleanup(worker.stop)
        worker.warm_up()
        slow = schemas.ClassificationResult(
            problem_type="factor", expression="x^60*y^60 - 1", confidence=1, needs_clarification=False
        )
        with patch.object(worker_module, "TIMEOUT_SECONDS", 1):
            self.assertIn("too long", worker.solve(slow).error_message)
        self.assertEqual(worker.solve(classify("2 + 2")).result, 4)


class TestChat(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(main.worker.stop)

    def ask(self, message):
        return main.chat(schemas.ChatRequest(message=message)).solver

    def test_rules_answer_without_calling_the_model(self):
        with patch.object(main, "classify_problem", side_effect=AssertionError("model called")):
            self.assertEqual(self.ask("2+2").result, 4)

    def test_model_classification_is_solved(self):
        c = schemas.ClassificationResult(
            problem_type="equation", expression="2*x = 8", confidence=1, needs_clarification=False
        )
        with patch.object(main, "classify_problem", return_value=c):
            self.assertEqual(self.ask("twice a number is eight").result, "x = 4")

    def test_model_cannot_squeeze_a_double_integral_into_a_single_one(self):
        squeezed = schemas.ClassificationResult(
            problem_type="integral", expression="x*y", confidence=1, needs_clarification=False
        )
        with patch.object(main, "classify_problem", return_value=squeezed):
            self.assertEqual(self.ask("double integral of x*y over the unit disk").error_message, main.MULTI_HELP)

    def test_model_can_supply_a_curved_region(self):
        disk = schemas.ClassificationResult(
            problem_type="integral", expression="x^2 + y^2", confidence=1, needs_clarification=False, integrals=[
                schemas.IntegralLevel(variable="y", lower_bound="-sqrt(1-x^2)", upper_bound="sqrt(1-x^2)"),
                schemas.IntegralLevel(variable="x", lower_bound="-1", upper_bound="1"),
            ],
        )
        with patch.object(main, "classify_problem", return_value=disk):
            self.assertIn("1.570796", self.ask("double integral of x^2+y^2 over the unit disk").result)

    def test_model_failures_are_friendly(self):
        request = httpx.Request("POST", "http://test")
        for error in (
            anthropic.APIConnectionError(request=request),
            anthropic.APITimeoutError(request=request),
            anthropic.RateLimitError("slow down", response=httpx.Response(429, request=request), body=None),
            TypeError("Could not resolve authentication method"),
        ):
            with self.subTest(type(error)), patch.object(main, "classify_problem", side_effect=error):
                self.assertEqual(self.ask("hello").error_message, main.MODEL_ERROR)

    def test_empty_refused_and_long_messages(self):
        self.assertFalse(self.ask("   ").success)
        self.assertFalse(self.ask("1+" * 1000 + "1").success)
        with patch.object(main, "classify_problem", return_value=None):
            self.assertEqual(self.ask("hello").error_message, main.MODEL_ERROR)

    def test_router_survives_garbage_from_the_model(self):
        for problem_type in [*SOLVERS, "nonsense"]:
            for expression in (None, "", "words here", "1/0", "x +", '__import__("os")'):
                with self.subTest(problem_type=problem_type, expression=expression):
                    route_problem(schemas.ClassificationResult(
                        problem_type=problem_type, expression=expression, expressions=[expression or ""],
                        operation="nope", order=-1, variable="", confidence=0, needs_clarification=True,
                    ))


if __name__ == "__main__":
    unittest.main()
