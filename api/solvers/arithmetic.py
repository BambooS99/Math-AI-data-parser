def add(numbers:list [int | float]) -> int | float:
    res = 0
    for i in numbers:
        res += i
    return res

def subtract(numbers: list [int | float]) -> int | float:
    if len(numbers) == 0:
        return 0
    res = numbers[0]
    for i in range(1, len(numbers)):
        res -= numbers[i]
    return res

def multiplication(numbers: list [int | float]) -> int | float:
    res = 1
    for i in numbers:
        res *= i
    return res

def divide(numbers: list [int | float]) -> int | float:
    if len(numbers) == 0:
        return 0
    res = numbers[0]
    for i in range(1, len(numbers)):
        if numbers[i] == 0:
            raise ZeroDivisionError("Cannot divide by zero")
        res /= numbers[i]
    return res

def tidy(value: int | float) -> int | float | str:
    """Hide binary rounding noise (0.1 + 0.2) and keep big ints exact in JavaScript."""
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError("That number is too large.")
        value = float(f"{value:.14g}")
        return int(value) if value.is_integer() and abs(value) < 2**53 else value
    return value if abs(value) < 2**53 else str(value)


