from pathlib import Path

from .analysis.parser import parse_module
from .graph.dependencies import build_graph
from .intelligence import rank_candidates
from .ingestion.repository import discover_python, open_local
from .models import Analysis


def analyze_repository(path: str | Path) -> Analysis:
    repository = open_local(path)
    parsed = {}
    warnings = []
    paths = discover_python(repository.root)
    for relative in paths:
        try:
            module = parse_module(repository.root, relative)
            parsed.setdefault(module.id, []).append(module)
        except (OSError, UnicodeError, SyntaxError, ValueError, LookupError) as exc:
            warnings.append(f"{relative.as_posix()}: {type(exc).__name__}: {exc}")
    ambiguous = {key for key, values in parsed.items() if len(values) > 1}
    for key in sorted(ambiguous):
        warnings.append(f"Ambiguous module {key}: " + ", ".join(m.path for m in parsed[key]))
    modules = {key: values[0] for key, values in parsed.items() if len(values) == 1}
    graph, issues = build_graph(modules, ambiguous)
    return Analysis(repository, modules, graph, rank_candidates(graph, modules), warnings, issues, len(paths))
