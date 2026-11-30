from typing import Union
from pydantic import BaseModel


"""this file will hold all of our classes"""

"""this handles the user's input and sends it to the LLM which can transform it into a usable type for our algorithm"""
class ChatRequest(BaseModel):
    message: str

"""one level of a double or triple integral"""
class IntegralLevel(BaseModel):
    variable: str
    lower_bound: str | None = None
    upper_bound: str | None = None

"""this creates the shape of the classifier function's return"""
class ClassificationResult(BaseModel):
    problem_type: str
    normalized_input: Union[list[int | float], str] = []
    expression: str | None = None
    variable: str = "x"
    lower_bound: str | float | int | None = None
    upper_bound: str | float | int | None = None
    expressions: list[str] = []
    integrals: list[IntegralLevel] = []
    operation: str | None = None
    order: int = 1
    point: str | None = None
    direction: str | None = None
    confidence: float
    needs_clarification: bool

"""This creates the shape for the router"""
class SolverResult(BaseModel):
    solver_used: str
    success: bool
    result: int | float | str | None = None
    steps: list[str] | None = None
    error_message: str | None = None

"""this prepares a shape of response for the user"""
class ChatResponse(BaseModel):
    message: str
    classification: ClassificationResult
    solver: SolverResult
