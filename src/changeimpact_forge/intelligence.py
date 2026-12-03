"""Explainable, configurable heuristics and a provisional internal JSON view."""
from dataclasses import asdict, dataclass, replace
import math
import networkx as nx

from .graph.impact import impact_for
from .models import Analysis, Module
from .ingestion.repository import read_source


@dataclass(frozen=True)
class ScoringWeights:
    lines: float = 0.25
    functions: float = 0.20
    classes: float = 0.15
    cyclomatic: float = 0.40
    incoming: float = 0.30
    outgoing: float = 0.15
    dependents: float = 0.40
    circular: float = 0.15

    def __post_init__(self):
        for group in ((self.lines, self.functions, self.classes, self.cyclomatic),
                      (self.incoming, self.outgoing, self.dependents, self.circular)):
            if any(not math.isfinite(w) or w < 0 for w in group) or sum(group) <= 0:
                raise ValueError("Each weight group must be finite, nonnegative, and have positive total")


def counts(module: Module) -> tuple[int, int]:
    funcs = sum(1 for s in module.symbols if s.kind in ("function", "async_function"))
    funcs += sum(len(s.methods) for s in module.symbols if s.kind == "class")
    return funcs, sum(1 for s in module.symbols if s.kind == "class")


def scores(graph: nx.DiGraph, modules: dict[str, Module], weights: ScoringWeights = ScoringWeights()) -> dict[str, dict]:
    output = {}
    for name, module in modules.items():
        impact = impact_for(graph, name)
        functions, classes = counts(module)
        incoming = len(set(graph.predecessors(name)) - {name})
        outgoing = len(set(graph.successors(name)) - {name})
        code = {"lines": min(module.line_count / 300, 1), "functions": min(functions / 15, 1),
                "classes": min(classes / 5, 1), "cyclomatic": min(module.cyclomatic_complexity / 30, 1)}
        structural = {"incoming": min(incoming / 10, 1), "outgoing": min(outgoing / 10, 1),
                      "dependents": min(len(impact.potentially_affected) / 20, 1), "circular": float(bool(impact.circular_with))}
        def weighted(values):
            return round(100 * sum(value * getattr(weights, key) for key, value in values.items()) / sum(getattr(weights, key) for key in values), 2)
        output[name] = {"code_complexity": weighted(code), "structural_impact": weighted(structural),
                        "measurements": {"source_lines": module.line_count, "functions": functions, "classes": classes,
                                         "cyclomatic_estimate": module.cyclomatic_complexity, "incoming": incoming,
                                         "outgoing": outgoing, "transitive_dependents": len(impact.potentially_affected),
                                         "in_cycle": bool(impact.circular_with)}}
    return output


def rank_candidates(graph: nx.DiGraph, modules: dict[str, Module], weights: ScoringWeights = ScoringWeights()):
    metrics = scores(graph, modules, weights)
    candidates = []
    for name, module in modules.items():
        impact = impact_for(graph, name)
        functions, classes = counts(module)
        if not impact.potentially_affected or not (functions or classes):
            continue
        # A small utility should not win by connectivity alone.
        substance = min(1.0, (functions + 2 * classes) / 3, module.line_count / 15)
        value = round((0.7 * metrics[name]["structural_impact"] + 0.3 * metrics[name]["code_complexity"]) * (0.35 + 0.65 * substance), 2)
        reasons = (f"{len(impact.direct_dependents)} direct and {len(impact.transitive_dependents)} indirect dependents",
                   f"{functions} functions/methods, {classes} classes and {module.line_count} source lines",
                   f"code score {metrics[name]['code_complexity']}, structural score {metrics[name]['structural_impact']}; substance factor {round(0.35 + 0.65 * substance, 2)}")
        candidates.append(replace(impact, ranking_score=value, explanation=reasons))
    return sorted(candidates, key=lambda item: (-item.ranking_score, item.module))


def intelligence_result(result: Analysis, weights: ScoringWeights = ScoringWeights()) -> dict:
    """Return JSON-serializable data; no source contents are included by default."""
    graph = result.graph
    metrics = scores(graph, result.modules, weights)
    cycles = sorted([sorted(c) for c in nx.strongly_connected_components(graph)
                     if len(c) > 1 or any(graph.has_edge(n, n) for n in c)])
    functions = sum(counts(m)[0] for m in result.modules.values())
    classes = sum(counts(m)[1] for m in result.modules.values())
    candidates = rank_candidates(graph, result.modules, weights)
    return {
        "schema_version": "provisional-internal-1",
        "repository": {"name": result.repository.name, "commit_sha": result.repository.commit_sha,
                       "workspace_reference": str(result.repository.root)},
        "summary": {"total_python_files": result.total_python_files, "parsed_modules": len(result.modules),
                    "total_source_lines": sum(m.line_count for m in result.modules.values()),
                    "total_functions_and_methods": functions, "total_classes": classes,
                    "internal_dependencies": graph.number_of_edges(),
                    "external_or_unresolved_imports": len(result.unresolved_imports),
                    "circular_dependency_groups": cycles,
                    "most_connected_modules": sorted(graph.nodes, key=lambda n: (-graph.degree(n), n))[:5],
                    "highest_impact_modules": sorted(graph.nodes, key=lambda n: (-len(impact_for(graph, n).potentially_affected), n))[:5]},
        "complexity_scores": metrics,
        "ranked_change_candidates": [asdict(c) for c in candidates],
        "dependencies": [{"from": a, "to": b, "evidence": data["evidence"]} for a, b, data in sorted(graph.edges(data=True))],
        "import_issues": result.unresolved_imports,
        "warnings": result.warnings,
        "source_access": {"included": False, "note": "Source is untrusted. Explicit controlled reads require review for sensitive content."},
    }


def read_candidate_excerpt(result: Analysis, module_id: str, start_line: int = 1, line_count: int = 20) -> str:
    """Explicit opt-in: caller must review the returned untrusted text for secrets."""
    if module_id not in {c.module for c in result.candidates}:
        raise ValueError("Module must be a ranked candidate")
    if start_line < 1 or not 1 <= line_count <= 50:
        raise ValueError("Excerpt must request 1 to 50 lines from a positive line number")
    source = read_source(result.repository.root, result.modules[module_id].path)
    excerpt = '\n'.join(source.splitlines()[start_line - 1:start_line - 1 + line_count])
    if len(excerpt.encode('utf-8')) > 8192:
        raise ValueError("Excerpt exceeds 8192 bytes")
    return excerpt
