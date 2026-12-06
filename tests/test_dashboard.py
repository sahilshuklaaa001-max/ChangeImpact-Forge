import json
from dataclasses import replace
from pathlib import Path

import networkx as nx
import pytest
from streamlit.testing.v1 import AppTest

from changeimpact_forge import analyze_repository
from changeimpact_forge.dashboard.helpers import COLORS, graph_view_nodes, prepare_graph, safe_export
from changeimpact_forge.models import Analysis, Repository
from changeimpact_forge.integration.contracts import IntegrationResult, ProgressEvent, VERSION

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "shopping"
CLONE = ROOT / "data" / "clones" / "pallets--itsdangerous"
APP = ROOT / "src" / "changeimpact_forge" / "dashboard" / "app.py"


def test_graph_directions_and_impact_colors():
    result = analyze_repository(FIXTURE)
    graph = prepare_graph(result, "shop.inventory")
    nodes = {n["label"]: n for n in graph.nodes}
    assert nodes["shop.inventory"]["color"] == COLORS["selected"]
    assert nodes["shop.cart"]["color"] == COLORS["direct"]
    assert nodes["shop.checkout"]["color"] == COLORS["indirect"]
    assert any(e["from"] == nodes["shop.cart"]["id"] and e["to"] == nodes["shop.inventory"]["id"] and e["arrows"] == "to" for e in graph.edges)


def test_graph_scopes_and_focus_do_not_change_analysis():
    result = analyze_repository(FIXTURE)
    source = result.modules['shop.cart']
    result.modules['tests.example'] = replace(source, id='tests.example', path='tests/test_cart.py')
    result.modules['docs.example'] = replace(source, id='docs.example', path='docs/demo.py')
    result.modules['examples.demo'] = replace(source, id='examples.demo', path='examples/demo.py')
    result.graph.add_edges_from([('tests.example', 'shop.cart'), ('docs.example', 'shop.cart'), ('examples.demo', 'shop.cart')])
    original_nodes, original_edges = set(result.graph), set(result.graph.edges)
    source_nodes = graph_view_nodes(result)
    assert not {'tests.example', 'docs.example', 'examples.demo'} & source_nodes
    assert graph_view_nodes(result, include_all=True) == original_nodes
    assert not graph_view_nodes(result, 'tests.example', focused=True)
    focused = graph_view_nodes(result, 'shop.cart', focused=True)
    assert focused == ({'shop.cart'} | (set(result.graph.successors('shop.cart')) & source_nodes))
    view = prepare_graph(result, 'shop.cart', focused=True)
    assert {n['label'] for n in view.nodes} == focused
    assert set(result.graph) == original_nodes and set(result.graph.edges) == original_edges


def test_graph_escapes_untrusted_tooltip_and_script():
    result = analyze_repository(FIXTURE)
    original = result.modules["shop.inventory"]
    hostile = '</script><img src=x onerror="alert(1)">'
    module = replace(original, id=hostile)
    graph = nx.DiGraph()
    graph.add_node(hostile)
    result = Analysis(Repository("demo", FIXTURE, None), {hostile: module}, graph, [])
    network = prepare_graph(result, hostile)
    assert "<img" not in network.nodes[0]["title"]
    assert "&lt;img" in network.nodes[0]["title"]
    assert hostile not in network.generate_html()


def test_export_redacts_untrusted_fields_and_keeps_structure():
    result = analyze_repository(FIXTURE)
    result.warnings.append("secret content C:\\Users\\person\\private")
    result.unresolved_imports.append({"statement": "secret content", "target": "secret"})
    result.repository = Repository("sensitive-name", FIXTURE, result.repository.commit_sha)
    exported = safe_export(result)
    output = json.loads(exported)
    assert "secret content" not in exported and "sensitive-name" not in exported and "shop." not in exported
    assert str(FIXTURE) not in exported
    assert output["summary"]["internal_dependencies"] == len(output["dependencies"])
    assert output["analysis_warning_count"] == 1
    assert output["ranked_change_candidates"]
    assert output["ranked_change_candidates"][0]["explanation"]


@pytest.mark.parametrize("repo", [FIXTURE, CLONE])
def test_dashboard_loads_real_analysis(repo):
    if not repo.exists():
        pytest.skip("Previously approved clone is not present")
    app = AppTest.from_file(str(APP), default_timeout=30).run()
    assert not app.exception
    app.text_input[0].set_value(str(repo))
    app.button[0].click().run(timeout=30)
    assert not app.exception
    assert any("Analysis complete" in item.value for item in app.success)
    assert app.selectbox and app.download_button


def test_dashboard_missing_path_is_reported():
    app = AppTest.from_file(str(APP), default_timeout=30).run()
    app.button[0].click().run()
    assert any("Enter a repository" in item.value for item in app.error)


def test_dashboard_graph_scope_and_focus_controls():
    app = AppTest.from_file(str(APP), default_timeout=30).run()
    app.text_input[0].set_value(str(FIXTURE))
    app.button[0].click().run(timeout=30)
    assert app.radio(key='graph_scope').value == 'Source only'
    app.radio(key='graph_scope').set_value('Full repository')
    app.checkbox(key='graph_focused').check().run(timeout=30)
    assert not app.exception
    assert app.checkbox(key='graph_focused').value


def test_dashboard_candidate_preparation_and_simulation_labels():
    app = AppTest.from_file(str(APP), default_timeout=30).run()
    app.text_input[0].set_value(str(FIXTURE))
    app.button[0].click().run(timeout=30)
    app.selectbox(key="integration_candidate").set_value("shop.inventory").run(timeout=30)
    next(button for button in app.button if button.label == "Prepare integration request").click().run(timeout=30)
    assert app.session_state["integration_request"].selected_candidate == "shop.inventory"
    assert next(button for button in app.button if button.label == "Generate tasks").disabled
    marker = "PRIVATE_SOURCE_CONTENT_SENTINEL"
    app.session_state["integration_simulation"] = IntegrationResult(
        VERSION, "completed", True,
        (ProgressEvent(1, "baseline", "passed", marker, True), ProgressEvent(2, marker, marker, marker, True)),
        validation={"baseline": marker}, task_status=marker, export_status=marker, error=marker,
    )
    app.run(timeout=30)
    assert not app.exception
    assert any("SIMULATED DATA" in item.value for item in app.warning)
    assert any("SIMULATED · baseline" in item.value for item in app.text)
    assert all(marker not in item.value for item in app.text)


def test_local_draft_requires_confirmation():
    app = AppTest.from_file(str(APP), default_timeout=30).run()
    app.text_input[0].set_value(str(FIXTURE))
    app.button[0].click().run(timeout=30)
    next(button for button in app.button if button.label == 'Generate unvalidated draft').click().run(timeout=30)
    assert not app.exception
    assert any('Confirm the local-only endpoint' in item.value for item in app.error)
