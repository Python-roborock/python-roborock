"""Conformance tests for public trait type annotations and Python 3.11+ compatibility.

Ensures public trait/API signatures can be resolved cleanly by ``typing.get_type_hints()``
at runtime (catching broken forward references and ``TYPE_CHECKING``-only leaks) and that
``AsyncGenerator`` annotations always specify both type arguments for Python 3.11/3.12
runtime compatibility.
"""

from __future__ import annotations

import ast
import functools
import inspect
import pathlib
import typing

import pytest

import roborock
import roborock.devices.traits
from roborock.devices.traits import Trait
from roborock.devices.traits.v1.common import V1TraitMixin
from tests.conformance.discovery import discover_classes, to_pytest_params


def _is_trait_class(cls: type) -> bool:
    if cls in (Trait, V1TraitMixin):
        return False
    return issubclass(cls, (Trait, V1TraitMixin)) or cls.__name__.endswith(("Trait", "Api"))


@pytest.mark.parametrize(
    "trait_cls",
    to_pytest_params(discover_classes(roborock.devices.traits, _is_trait_class)),
)
def test_public_trait_type_hints_are_resolvable(trait_cls: type) -> None:
    """All public trait methods and properties must resolve with typing.get_type_hints()."""
    for name, member in inspect.getmembers(trait_cls):
        if name.startswith("_") and name != "__init__":
            continue
        if isinstance(member, property):
            func = member.fget
        elif isinstance(member, functools.cached_property):
            func = member.func
        else:
            func = member
        if not callable(func):
            continue
        if not getattr(func, "__module__", "").startswith("roborock"):
            continue
        try:
            typing.get_type_hints(func)
        except Exception as err:  # noqa: BLE001
            pytest.fail(
                f"Failed to resolve runtime type hints on {trait_cls.__module__}.{trait_cls.__name__}.{name}: "
                f"{type(err).__name__}: {err}. Avoid TYPE_CHECKING-only annotations or unresolvable forward refs."
            )


def test_async_generator_annotations_specify_send_type() -> None:
    """AsyncGenerator annotations must include both YieldType and SendType for Python 3.11/3.12."""
    package_root = pathlib.Path(roborock.__file__).parent
    violations: list[str] = []
    for py_file in sorted(package_root.rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Subscript):
                continue
            is_async_gen = (isinstance(node.value, ast.Name) and node.value.id == "AsyncGenerator") or (
                isinstance(node.value, ast.Attribute) and node.value.attr == "AsyncGenerator"
            )
            if is_async_gen and not (isinstance(node.slice, ast.Tuple) and len(node.slice.elts) == 2):
                rel = py_file.relative_to(package_root.parent)
                violations.append(f"{rel}:{node.lineno}")
    assert not violations, (
        "AsyncGenerator must specify both type arguments (e.g. AsyncGenerator[T, None]) "
        f"for Python 3.11/3.12 runtime compatibility. Violations: {violations}"
    )
