import ast
import hashlib
from pathlib import Path

from ..ingestion.repository import read_source
from ..models import Import, Module, Symbol


def module_id(path: Path) -> str:
    parts = list(path.with_suffix("").parts)
    if parts and parts[0] == "src":
        parts.pop(0)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts) or "__root__"


def _symbol(node: ast.AST) -> Symbol:
    if isinstance(node, ast.ClassDef):
        methods = tuple(_symbol(n) for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))
        return Symbol(node.name, "class", node.lineno, methods=methods)
    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    signature = f"{prefix} {node.name}({ast.unparse(node.args)})"
    if node.returns:
        signature += f" -> {ast.unparse(node.returns)}"
    return Symbol(node.name, "async_function" if prefix.startswith("async") else "function", node.lineno, signature)


def parse_module(root: Path, relative: Path) -> Module:
    source = read_source(root, relative)
    tree = ast.parse(source, filename=relative.as_posix())
    imports = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.append(Import(None, tuple(a.name for a in node.names), 0, node.lineno, ast.get_source_segment(source, node) or ast.unparse(node), False))
        elif isinstance(node, ast.ImportFrom):
            imports.append(Import(node.module, tuple(a.name for a in node.names), node.level, node.lineno, ast.get_source_segment(source, node) or ast.unparse(node), True))
    imports.sort(key=lambda item: item.line)
    symbols = tuple(_symbol(n) for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)))
    # A transparent syntactic estimate, not a control-flow graph.
    decisions = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.IfExp, ast.ExceptHandler, ast.comprehension, ast.Assert)
    complexity = sum(1 for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))
    complexity += sum(1 for n in ast.walk(tree) if isinstance(n, decisions))
    complexity += sum(max(0, len(n.values) - 1) for n in ast.walk(tree) if isinstance(n, ast.BoolOp))
    complexity += sum(1 for n in ast.walk(tree) if isinstance(n, ast.match_case) and n.pattern.__class__ is not ast.MatchAs)
    fingerprint = hashlib.sha256(source.encode("utf-8")).hexdigest()
    return Module(module_id(relative), relative.as_posix(), relative.name == "__init__.py", ast.get_docstring(tree), len(source.splitlines()), symbols, tuple(imports), complexity, fingerprint)
