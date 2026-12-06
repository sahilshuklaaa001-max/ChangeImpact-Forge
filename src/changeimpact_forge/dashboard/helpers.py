"""Presentation and deliberately restricted export helpers."""
from __future__ import annotations

import html
import json

from pyvis.network import Network

from changeimpact_forge.graph.impact import impact_for
from changeimpact_forge.intelligence import intelligence_result, scores

COLORS = {"selected": "#f8c55c", "direct": "#40c9ae", "indirect": "#987bec", "low": "#527296", "medium": "#3c8aca", "high": "#ed875d"}


def graph_view_nodes(result, selected=None, *, include_all=False, focused=False):
    """Select display nodes without changing the analysis graph or its scores."""
    def is_source(module):
        parts = str(module.path).replace('\\', '/').lower().split('/')
        return (not any(part in {'test', 'tests', 'example', 'examples', 'doc', 'docs', 'documentation'} for part in parts[:-1])
                and not parts[-1].startswith('test_') and not parts[-1].endswith('_test.py'))

    nodes = set(result.graph.nodes) if include_all else {
        name for name in result.graph.nodes if name in result.modules and is_source(result.modules[name])
    }
    if focused:
        nodes &= ({selected} | set(result.graph.successors(selected))) if selected in nodes else set()
    return nodes


def prepare_graph(result, selected=None, *, include_all=False, focused=False):
    full_graph = result.graph
    graph = full_graph.subgraph(graph_view_nodes(result, selected, include_all=include_all, focused=focused))
    metric = scores(full_graph, result.modules)
    impact = impact_for(full_graph, selected) if selected in full_graph else None
    direct = set(impact.direct_dependents) if impact else set()
    indirect = set(impact.transitive_dependents) if impact else set()
    network = Network(height="560px", width="100%", directed=True, bgcolor="#111d2c", font_color="#e5eef9", cdn_resources="in_line")
    for index, name in enumerate(sorted(graph.nodes)):
        # Numeric node IDs avoid placing untrusted values in HTML identifiers.
        score = metric[name]["structural_impact"]
        category = "selected" if name == selected else "direct" if name in direct else "indirect" if name in indirect else "high" if score >= 50 else "medium" if score >= 20 else "low"
        network.add_node(index, label=name, title=f"{html.escape(name, quote=True)}<br>Structural impact: {score:.2f}/100", color=COLORS[category], size=12 + score * .22)
    ids = {name: index for index, name in enumerate(sorted(graph.nodes))}
    for source, target in sorted(graph.edges):
        network.add_edge(ids[source], ids[target], arrows="to", color="#73849b")
    network.set_options(json.dumps({"interaction": {"hover": True, "navigationButtons": True, "zoomView": True},
                                    "physics": {"solver": "forceAtlas2Based", "forceAtlas2Based": {"gravitationalConstant": -80, "springLength": 180, "springConstant": 0.04, "avoidOverlap": 0.8},
                                                "stabilization": {"enabled": True, "iterations": 400, "fit": True}},
                                    "edges": {"smooth": False}}))
    return network


def safe_export(result):
    """Pseudonymize identifiers and whitelist numeric, engine-derived fields.

    No repository-provided free text, source, filenames, paths or exception text
    is exported. Scores and graph structure can still reveal sensitive metadata.
    """
    data = intelligence_result(result)
    ids = {name: f"module_{i:04d}" for i, name in enumerate(sorted(result.modules), 1)}
    summary = data["summary"]
    summary["most_connected_modules"] = [ids[n] for n in summary["most_connected_modules"]]
    summary["highest_impact_modules"] = [ids[n] for n in summary["highest_impact_modules"]]
    summary["circular_dependency_groups"] = [[ids[n] for n in group] for group in summary["circular_dependency_groups"]]
    candidates = []
    for candidate in data["ranked_change_candidates"]:
        candidates.append({"module": ids[candidate["module"]], "ranking_score": candidate["ranking_score"], "explanation": candidate["explanation"],
                           "direct_dependents": [ids[n] for n in candidate["direct_dependents"]],
                           "indirect_dependents": [ids[n] for n in candidate["transitive_dependents"]],
                           "potentially_affected": [ids[n] for n in candidate["potentially_affected"]],
                           "distances": {ids[n]: distance for n, distance in candidate["distances"].items()},
                           "circular_with": [ids[n] for n in candidate["circular_with"]]})
    output = {"schema_version": "provisional-dashboard-export-1", "repository": {"name": "redacted", "commit_sha": data["repository"]["commit_sha"]},
              "summary": summary, "complexity_scores": {ids[n]: score for n, score in data["complexity_scores"].items()},
              "ranked_change_candidates": candidates,
              "dependencies": [{"from": ids[a], "to": ids[b], "evidence_lines": [item["line"] for item in details.get("evidence", [])]} for a, b, details in sorted(result.graph.edges(data=True))],
              "analysis_warning_count": len(data["warnings"]), "import_issue_count": len(data["import_issues"]),
              "privacy": "Identifiers pseudonymized; source, paths, names and diagnostic text omitted. Structural metadata remains sensitive."}
    return json.dumps(output, indent=2, ensure_ascii=True)
