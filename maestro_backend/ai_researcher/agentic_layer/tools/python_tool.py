import os
from pydantic import BaseModel, Field
from typing import Dict, Any

# exec() with empty builtins is trivially escapable (e.g. via ().__class__.__mro__), so this
# tool is disabled unless an operator explicitly opts in and accepts that LLM-chosen code will
# run inside the backend process. It is not registered with the agents by default.
UNSAFE_PYTHON_TOOL_ENV = "MAESTRO_ENABLE_UNSAFE_PYTHON_TOOL"


def unsafe_python_tool_enabled() -> bool:
    return os.getenv(UNSAFE_PYTHON_TOOL_ENV, "false").lower() == "true"

# Define the input schema
class PythonCodeInput(BaseModel):
    code: str = Field(..., description="A string containing Python code to execute in a restricted environment.")
    # timeout: int = Field(10, description="Timeout in seconds for code execution.") # Optional timeout

class PythonTool:
    """
    Placeholder tool for executing Python code in a sandboxed/restricted environment.
    WARNING: Executing arbitrary code is highly dangerous. This requires a secure sandbox.
    """
    def __init__(self):
        self.name = "python_executor"
        self.description = "Executes a snippet of Python code in a restricted environment. Useful for complex calculations, data manipulation, or simulations not covered by other tools. Use with extreme caution."
        self.parameters_schema = PythonCodeInput
        print("PythonTool initialized (Placeholder - No Sandbox!).")

    def execute(self, code: str) -> Dict[str, Any]:
        """
        Executes the Python code (Placeholder implementation - UNSAFE).

        Args:
            code: The Python code string to execute.

        Returns:
            A dictionary containing the standard output, standard error, or an execution error message.
        """
        if not unsafe_python_tool_enabled():
            return {
                "stdout": "",
                "stderr": "",
                "error": f"The Python executor is disabled (no sandbox). Set {UNSAFE_PYTHON_TOOL_ENV}=true to enable it at your own risk.",
            }
        print(f"Executing Python Tool (Placeholder - UNSAFE) with code:\n---\n{code}\n---")
        # --- Placeholder & UNSAFE Logic ---
        # WARNING: NEVER use exec() or eval() directly on untrusted input in production.
        # A real implementation MUST use a secure sandbox environment like:
        # - Docker containers
        # - RestrictedPython library
        # - WebAssembly runtimes (e.g., Pyodide)
        # - Dedicated code execution APIs (e.g., Judge0, Piston)

        # This placeholder is extremely basic and unsafe, just for demonstrating the concept.
        import io
        import sys
        from contextlib import redirect_stdout, redirect_stderr

        stdout_capture = io.StringIO()
        stderr_capture = io.StringIO()
        result = {"stdout": "", "stderr": "", "error": None}

        try:
            with redirect_stdout(stdout_capture), redirect_stderr(stderr_capture):
                # UNSAFE: Direct execution
                exec(code, {'__builtins__': {}}, {}) # Extremely limited builtins for slight safety

            result["stdout"] = stdout_capture.getvalue()
            result["stderr"] = stderr_capture.getvalue()
            print("Python Tool execution finished (Placeholder).")

        except Exception as e:
            print(f"Python Tool execution failed: {e}")
            result["error"] = f"Execution Error: {type(e).__name__}: {e}"
            result["stderr"] = stderr_capture.getvalue() # Capture stderr even on exception

        finally:
            stdout_capture.close()
            stderr_capture.close()

        return result