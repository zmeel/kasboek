"""Enforce the hard rule: no function or method is longer than 20 lines.

A function is measured from its ``def`` line up to and including its last line,
excluding the docstring. Blank lines and comments count.
"""

import ast
from collections.abc import Iterator
from pathlib import Path

MAX_FUNCTION_LINES = 20
PROJECT_ROOT = Path(__file__).resolve().parent.parent
CHECKED_DIRECTORIES = ("app", "migrations", "tests")

FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef


def test_no_function_is_longer_than_the_maximum() -> None:
    violations = [
        f"{path.relative_to(PROJECT_ROOT)}:{node.lineno} {node.name} ({length} regels)"
        for path, node in functions_in_project()
        if (length := function_length(node)) > MAX_FUNCTION_LINES
    ]
    assert not violations, "Functies langer dan 20 regels:\n" + "\n".join(violations)


def test_docstring_is_not_counted() -> None:
    source = 'def f():\n    """Line one.\n\n    Line three.\n    """\n    return 1\n'
    node = parse_functions(source)[0]
    assert function_length(node) == 2


def test_body_lines_are_counted() -> None:
    source = "def f():\n    a = 1\n\n    # comment\n    return a\n"
    node = parse_functions(source)[0]
    assert function_length(node) == 5


def function_length(node: FunctionNode) -> int:
    """Lines from the def line to the last line, minus the docstring."""
    end_line = node.end_lineno or node.lineno
    return end_line - node.lineno + 1 - docstring_length(node)


def docstring_length(node: FunctionNode) -> int:
    """Number of lines taken by the function's docstring, or 0 without one."""
    first = node.body[0]
    is_docstring = (
        isinstance(first, ast.Expr)
        and isinstance(first.value, ast.Constant)
        and isinstance(first.value.value, str)
    )
    if not is_docstring:
        return 0
    return (first.end_lineno or first.lineno) - first.lineno + 1


def functions_in_project() -> Iterator[tuple[Path, FunctionNode]]:
    """All function and method definitions in the checked directories."""
    for directory in CHECKED_DIRECTORIES:
        for path in sorted((PROJECT_ROOT / directory).rglob("*.py")):
            for node in parse_functions(path.read_text(encoding="utf-8")):
                yield path, node


def parse_functions(source: str) -> list[FunctionNode]:
    """Every (nested) function definition in the source code."""
    tree = ast.parse(source)
    return [node for node in ast.walk(tree) if isinstance(node, FunctionNode)]
