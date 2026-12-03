import networkx as nx

from ..models import Impact


def impact_for(graph: nx.DiGraph, module: str) -> Impact:
    reverse = graph.reverse(copy=False)
    distances = dict(nx.single_source_shortest_path_length(reverse, module))
    distances.pop(module, None)
    direct = set(graph.predecessors(module)) - {module}
    affected = set(distances)
    cycle = next(component for component in nx.strongly_connected_components(graph) if module in component)
    circular = set(cycle) - {module}
    if graph.has_edge(module, module):
        circular.add(module)
    return Impact(module, tuple(sorted(direct)), tuple(sorted(affected - direct)), tuple(sorted(affected)), dict(sorted(distances.items())), tuple(sorted(circular)))


def ranked_candidates(graph: nx.DiGraph) -> list[Impact]:
    candidates = [impact_for(graph, node) for node in graph.nodes]
    return sorted((c for c in candidates if c.potentially_affected), key=lambda c: (-len(c.potentially_affected), -len(c.direct_dependents), c.module))
