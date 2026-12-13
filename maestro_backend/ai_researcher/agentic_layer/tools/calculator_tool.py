from pydantic import BaseModel, Field
from typing import Dict, Any # Import Dict and Any
import ast
import math
import operator

# Define the input schema
class CalculatorInput(BaseModel):
    expression: str = Field(..., description="The mathematical expression to evaluate (e.g., '5 * (3 + 2)^2'). Supports basic arithmetic (+, -, *, /, **) and common math functions (sqrt, pow, sin, cos, tan, log, log10).")

# Limited set of allowed operations and functions for safety
ALLOWED_NAMES = {
    "sqrt": math.sqrt,
    "pow": math.pow,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "log": math.log,
    "log10": math.log10,
    "pi": math.pi,
    "e": math.e,
    # Basic operators are handled by eval, but could be explicitly listed if using a safer parser
}

# Size limits: Python ints are unbounded, so e.g. 9**9**9**9 would hang the whole backend.
MAX_EXPRESSION_LENGTH = 1000
MAX_INT_BITS = 4096        # largest integer result/operand allowed (~1233 decimal digits)
MAX_EXPONENT = 10000

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.BitXor: operator.xor,  # kept for backward compatibility with the old eval()-based version
}
_UNARY_OPS = {ast.UAdd: operator.pos, ast.USub: operator.neg}


def _check_magnitude(value):
    if isinstance(value, int) and not isinstance(value, bool) and value.bit_length() > MAX_INT_BITS:
        raise ValueError("Result is too large")
    return value


def _safe_pow(base, exponent):
    if isinstance(base, int) and isinstance(exponent, int):
        if abs(exponent) > MAX_EXPONENT:
            raise ValueError("Exponent is too large")
        if exponent > 0 and abs(base) > 1 and exponent * math.log2(abs(base)) > MAX_INT_BITS:
            raise ValueError("Result is too large")
    return base ** exponent  # float ** float raises OverflowError instead of hanging


def _evaluate_node(node):
    """Evaluate an arithmetic AST node using only numbers, the operators above and ALLOWED_NAMES."""
    if isinstance(node, ast.Expression):
        return _evaluate_node(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return _check_magnitude(node.value)
    if isinstance(node, ast.Name):
        if node.id not in ALLOWED_NAMES or callable(ALLOWED_NAMES[node.id]):
            raise NameError(f"Use of disallowed name '{node.id}' in expression")
        return ALLOWED_NAMES[node.id]
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left, right = _evaluate_node(node.left), _evaluate_node(node.right)
        if isinstance(node.op, ast.Pow):
            return _check_magnitude(_safe_pow(left, right))
        return _check_magnitude(_BIN_OPS[type(node.op)](left, right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_evaluate_node(node.operand))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
        func = ALLOWED_NAMES.get(node.func.id)
        if not callable(func):
            raise NameError(f"Use of disallowed name '{node.func.id}' in expression")
        args = [_evaluate_node(arg) for arg in node.args]
        return _check_magnitude(func(*args))
    raise ValueError(f"Unsupported syntax in expression: {type(node).__name__}")

class CalculatorTool:
    """
    A tool for performing mathematical calculations. Uses a safer eval approach.
    """
    def __init__(self):
        self.name = "calculator"
        self.description = "Evaluates mathematical expressions. Supports basic arithmetic (+, -, *, /, **) and functions like sqrt, pow, sin, cos, tan, log, log10."
        self.parameters_schema = CalculatorInput
        print("CalculatorTool initialized.")

    def _safe_eval(self, expression: str):
        """Safely evaluates a mathematical expression (AST walk, no eval, bounded integer sizes)."""
        if len(expression) > MAX_EXPRESSION_LENGTH:
            raise ValueError("Expression is too long")
        try:
            tree = ast.parse(expression, mode="eval")
        except SyntaxError as e:
            raise ValueError(f"Invalid syntax in expression: {e}")

        # Validate names used in the expression
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and node.id not in ALLOWED_NAMES:
                raise NameError(f"Use of disallowed name '{node.id}' in expression")

        # Evaluate using the allowed names only
        try:
            result = _evaluate_node(tree)
            # Check result type - should be numeric
            if not isinstance(result, (int, float)):
                 raise TypeError(f"Calculation result is not a number: {type(result)}")
            return result
        except Exception as e:
            # Catch potential runtime errors during evaluation
            raise ValueError(f"Error during calculation: {e}")


    def execute(self, expression: str) -> Dict[str, Any]:
        """
        Executes the calculation.

        Args:
            expression: The mathematical expression string.

        Returns:
            A dictionary containing the result or an error message.
        """
        print(f"Executing Calculator Tool with expression: '{expression}'")
        try:
            result = self._safe_eval(expression)
            print(f"Calculation result: {result}")
            return {"result": result}
        except (ValueError, NameError, TypeError, Exception) as e:
            print(f"Calculation failed: {e}")
            return {"error": str(e)}
