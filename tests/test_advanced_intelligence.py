import json
import os
import subprocess
from pathlib import Path

import networkx as nx
import pytest

from changeimpact_forge import analyze_repository
from changeimpact_forge.ingestion.repository import open_local
from changeimpact_forge.intelligence import ScoringWeights, intelligence_result, rank_candidates, read_candidate_excerpt, scores

FIXTURE = Path(__file__).parent / "fixtures" / "shopping"


def test_commit_sha_with_real_local_commit(tmp_path):
    env = os.environ.copy()
    env.update({"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_AUTHOR_NAME": "Fixture", "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
                "GIT_COMMITTER_NAME": "Fixture", "GIT_COMMITTER_EMAIL": "fixture@example.invalid"})
    def git(*args):
        return subprocess.run(["git", "-c", f"core.hooksPath={os.devnull}", "-C", str(tmp_path), *args],
                              check=True, capture_output=True, text=True, env=env).stdout.strip()
    git("init")
    (tmp_path / "example.py").write_text("value = 1\n")
    git("add", "example.py")
    git("commit", "-m", "Fixture commit")
    assert open_local(tmp_path).commit_sha == git("rev-parse", "HEAD")


def test_summary_json_and_cycle():
    result = analyze_repository(FIXTURE)
    data = json.loads(json.dumps(intelligence_result(result)))
    assert data["summary"]["total_python_files"] == 6
    assert data["summary"]["circular_dependency_groups"] == [["shop.invoice", "shop.payment"]]
    assert data["summary"]["internal_dependencies"] == result.graph.number_of_edges()
    assert data["source_access"]["included"] is False
    assert data["dependencies"][0]["evidence"]


def test_scores_ranges_weights_and_empty_graph():
    assert scores(nx.DiGraph(), {}) == {}
    assert rank_candidates(nx.DiGraph(), {}) == []
    with pytest.raises(ValueError):
        ScoringWeights(lines=-1)
    with pytest.raises(ValueError):
        ScoringWeights(lines=0, functions=0, classes=0, cyclomatic=0)
    result = analyze_repository(FIXTURE)
    values = scores(result.graph, result.modules)
    assert all(0 <= v["code_complexity"] <= 100 and 0 <= v["structural_impact"] <= 100 for v in values.values())
    assert values["shop.payment"]["measurements"]["in_cycle"]
    assert scores(result.graph, result.modules, ScoringWeights(lines=1, functions=0, classes=0, cyclomatic=0))["shop.inventory"]["code_complexity"] != values["shop.inventory"]["code_complexity"]


def test_candidate_excludes_empty_initializer_and_disconnected(tmp_path):
    (tmp_path / "__init__.py").write_text('"""empty"""\n')
    (tmp_path / "isolated.py").write_text("def work():\n    return 1\n")
    (tmp_path / "use.py").write_text("import isolated\n")
    result = analyze_repository(tmp_path)
    assert [c.module for c in result.candidates] == ["isolated"]
    assert result.candidates[0].explanation and result.candidates[0].ranking_score >= 0
    assert not rank_candidates(nx.DiGraph([( "a", "b")]), {})


def test_candidate_excerpt_is_bounded():
    result = analyze_repository(FIXTURE)
    assert "def available" in read_candidate_excerpt(result, "shop.inventory")
    with pytest.raises(ValueError):
        read_candidate_excerpt(result, "shop.inventory", line_count=51)
    with pytest.raises(ValueError):
        read_candidate_excerpt(result, "shop.checkout")


def test_cyclomatic_estimate(tmp_path):
    (tmp_path / "m.py").write_text("def f(x):\n    if x and x > 1:\n        return 1\n    return 0\n")
    assert analyze_repository(tmp_path).modules["m"].cyclomatic_complexity == 3
