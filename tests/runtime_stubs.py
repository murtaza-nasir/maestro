"""
Helpers for unit tests that import backend modules without the heavy ML stack.

install_heavy_dependency_stubs() registers placeholder packages for torch,
FlagEmbedding and marker (only needed transitively by the agent modules) so
modules such as ai_researcher.agentic_layer.async_context_manager can be
imported in a light virtualenv. Import backend modules after calling it, with
PYTHONPATH=maestro_backend.
"""
import importlib.abc
import importlib.machinery
import os
import sys
import types
from unittest.mock import MagicMock

HEAVY_ROOTS = {"torch", "FlagEmbedding", "marker"}


class _StubModule(types.ModuleType):
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        value = MagicMock(name=f"{self.__name__}.{name}")
        setattr(self, name, value)
        return value


class _StubFinder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def find_spec(self, fullname, path, target=None):
        if fullname.split(".")[0] in HEAVY_ROOTS:
            return importlib.machinery.ModuleSpec(fullname, self, is_package=True)
        return None

    def create_module(self, spec):
        module = _StubModule(spec.name)
        module.__path__ = []
        return module

    def exec_module(self, module):
        pass


def install_heavy_dependency_stubs():
    """Idempotently install the stub finder and import modules in the app's order."""
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    if not any(isinstance(f, _StubFinder) for f in sys.meta_path):
        for root in list(HEAVY_ROOTS):
            try:
                __import__(root)
                HEAVY_ROOTS.discard(root)  # Real package available; do not shadow it
            except Exception:
                pass
        sys.meta_path.insert(0, _StubFinder())
    # database.crud must be imported before api.schemas to avoid an import cycle
    # (this is the order main.py ends up using)
    import database.crud  # noqa: F401
