import networkx as nx

from ..models import Module


def build_graph(modules: dict[str, Module], ambiguous_ids: set[str] | None = None):
    graph = nx.DiGraph()
    graph.add_nodes_from(modules)
    issues = []
    ambiguous_ids = ambiguous_ids or set()
    known = set(modules) | ambiguous_ids
    roots = {name.split('.')[0] for name in known}

    def record(source, imp, target, kind):
        issues.append({"source": source, "line": imp.line, "statement": imp.statement, "target": target, "kind": kind})

    def add(source, target, imp):
        evidence = {"line": imp.line, "statement": imp.statement}
        if graph.has_edge(source, target):
            graph[source][target]["evidence"].append(evidence)
        else:
            graph.add_edge(source, target, evidence=[evidence])

    for source, module in modules.items():
        for imp in module.imports:
            if not imp.is_from:
                for target in imp.names:
                    if target in ambiguous_ids:
                        record(source, imp, target, "ambiguous")
                    elif target in modules:
                        add(source, target, imp)
                    else:
                        kind = "unresolved_internal" if target.split('.')[0] in roots else "external_or_unresolved"
                        record(source, imp, target, kind)
                continue
            package = source.split('.') if module.is_package else source.split('.')[:-1]
            if imp.level:
                ascend = imp.level - 1
                if not package or ascend >= len(package):
                    record(source, imp, imp.module or "", "invalid_relative")
                    continue
                base_parts = package[:len(package) - ascend] if ascend else package
                base = '.'.join(base_parts + (imp.module.split('.') if imp.module else []))
            else:
                base = imp.module or ""
            # A from-import may refer to attributes, so only resolve named
            # children that actually exist and the explicit base module.
            targets = ([base] if base else []) + [f"{base}.{name}" for name in imp.names if name != "*"]
            resolved = False
            ambiguous = False
            for target in targets:
                if target in ambiguous_ids:
                    record(source, imp, target, "ambiguous")
                    ambiguous = True
                elif target in modules:
                    add(source, target, imp)
                    resolved = True
            if not resolved and not ambiguous:
                target = base if imp.is_from else ', '.join(targets)
                root = (base or (targets[0] if targets else "")).split('.')[0]
                kind = "unresolved_internal" if imp.level or root in roots else "external_or_unresolved"
                record(source, imp, target, kind)
            elif imp.is_from and base in known:
                # Names may be attributes or dynamically exposed submodules.
                for name in imp.names:
                    child = f"{base}.{name}"
                    if name != '*' and child not in known:
                        record(source, imp, child, "unresolved_symbol_or_submodule")
    return graph, issues
