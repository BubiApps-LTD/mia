# SPDX-License-Identifier: AGPL-3.0-only

"""Static import scan shared by the security gate suites (egress:test, sandbox:test).

Walks every ``*.py`` file under a package root with ``ast`` and reports each import of a banned module
(``import x``, ``from x import y``, ``__import__("x")``, ``importlib.import_module("x")``) made by a module
that is not inside one of the allowed packages.
"""

import ast
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ImportViolation:
    module: str  # dotted name of the importing module
    imported: str  # dotted name of the banned import
    line: int

    def __str__(self) -> str:
        return f"{self.module}:{self.line} imports {self.imported}"


def _module_name(root: Path, path: Path) -> str:
    parts = list(path.relative_to(root.parent).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _within(name: str, packages: frozenset[str] | set[str]) -> bool:
    return any(name == p or name.startswith(p + ".") for p in packages)


def _imports(tree: ast.AST) -> list[tuple[str, int]]:
    found: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += [(alias.name, node.lineno) for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found.append((node.module, node.lineno))
            found += [(f"{node.module}.{alias.name}", node.lineno) for alias in node.names]
        elif isinstance(node, ast.Call) and node.args:
            func = node.func
            name = (
                func.id
                if isinstance(func, ast.Name)
                else func.attr
                if isinstance(func, ast.Attribute)
                else ""
            )
            arg = node.args[0]
            if (
                name in {"__import__", "import_module"}
                and isinstance(arg, ast.Constant)
                and isinstance(arg.value, str)
            ):
                found.append((arg.value, node.lineno))
    return found


def banned_imports(
    package_root: Path, banned: frozenset[str] | set[str], allowed: frozenset[str] | set[str]
) -> list[ImportViolation]:
    """Imports of ``banned`` modules (or their submodules) outside the ``allowed`` packages."""
    violations: list[ImportViolation] = []
    for path in sorted(package_root.rglob("*.py")):
        module = _module_name(package_root, path)
        if _within(module, allowed):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        seen: set[tuple[str, int]] = set()
        for imported, line in _imports(tree):
            if _within(imported, banned):
                top = next(b for b in banned if _within(imported, {b}))
                if (top, line) not in seen:
                    seen.add((top, line))
                    violations.append(ImportViolation(module, imported, line))
    return violations


def plant(root: Path, modules: dict[str, str]) -> Path:
    """Write a throwaway package tree under ``root`` and return the top package directory."""
    top = ""
    for dotted, source in modules.items():
        top = dotted.split(".")[0]
        path = root.joinpath(*dotted.split(".")).with_suffix(".py")
        path.parent.mkdir(parents=True, exist_ok=True)
        for parent in (path.parent, *path.parent.parents):
            if parent == root:
                break
            (parent / "__init__.py").touch()
        path.write_text(source, encoding="utf-8")
    return root / top
