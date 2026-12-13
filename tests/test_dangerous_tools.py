"""
Tests for the calculator size limits and the disabled Python executor.

The tools package __init__ imports the whole research stack, so the two modules are loaded
directly from their files.
"""
import importlib.util
import pathlib
import time

import pytest

TOOLS_DIR = pathlib.Path(__file__).resolve().parents[1] / "maestro_backend" / "ai_researcher" / "agentic_layer" / "tools"


def _load(name):
    spec = importlib.util.spec_from_file_location(f"_test_{name}", TOOLS_DIR / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def calculator():
    return _load("calculator_tool").CalculatorTool()


@pytest.mark.parametrize("expression,expected", [
    ("5 * (3 + 2) ** 2", 125),
    ("sqrt(16) + pow(2, 3)", 12.0),
    ("2 ** 100", 2 ** 100),
    ("-3 + 10 / 4", -0.5),
    ("7 // 2 + 7 % 2", 4),
    ("log10(1000)", 3.0),
    ("pi * 2", 3.141592653589793 * 2),
    ("5 ^ 3", 6),  # XOR, as with the previous eval() implementation
])
def test_calculator_still_works(calculator, expression, expected):
    assert calculator.execute(expression) == {"result": pytest.approx(expected)}


@pytest.mark.parametrize("expression", [
    "9**9**9**9",
    "9**(9**9)",
    "10**100000",
    "(10**1000)**10",
    "2**4097",
    "1" * 2000,
])
def test_calculator_refuses_huge_results_quickly(calculator, expression):
    start = time.monotonic()
    result = calculator.execute(expression)
    assert "error" in result
    assert time.monotonic() - start < 1.0


@pytest.mark.parametrize("expression", [
    "().__class__",
    "__import__('os').system('echo hi')",
    "[x for x in (1, 2)]",
    "sqrt.__self__",
    "open('/etc/passwd')",
    "'a' * 10",
])
def test_calculator_rejects_non_arithmetic(calculator, expression):
    assert "error" in calculator.execute(expression)


def test_python_tool_disabled_by_default(monkeypatch):
    monkeypatch.delenv("MAESTRO_ENABLE_UNSAFE_PYTHON_TOOL", raising=False)
    tool = _load("python_tool").PythonTool()
    result = tool.execute("print('should not run')")
    assert result["stdout"] == ""
    assert "disabled" in result["error"]


def test_python_tool_not_registered_by_controller():
    source = (TOOLS_DIR.parent / "controller" / "core_controller.py").read_text(encoding="utf-8")
    assert "PythonTool()" not in source
