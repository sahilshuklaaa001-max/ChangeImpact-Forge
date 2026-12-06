from pathlib import Path

import pytest

from changeimpact_forge import analyze_repository
from changeimpact_forge.graph.impact import impact_for
from changeimpact_forge.ingestion.repository import clone_github, discover_python, open_local, read_source

FIXTURE = Path(__file__).parent / "fixtures" / "shopping"


def test_shopping_extraction_and_discovery():
    result = analyze_repository(FIXTURE)
    assert len(discover_python(FIXTURE)) == 6
    assert len(result.modules) == 6
    assert result.modules["shop.inventory"].docstring == "Inventory information."
    assert result.modules["shop.inventory"].line_count == 5
    cart = result.modules["shop.cart"].symbols[0]
    assert (cart.name, cart.kind, cart.line) == ("Cart", "class", 4)
    assert cart.methods[0].signature == "def add(self, item: str, quantity: int=1) -> None"
    function = result.modules["shop.checkout"].symbols[0]
    assert function.kind == "async_function" and function.line == 5


def test_imports_graph_and_impact():
    result = analyze_repository(FIXTURE)
    graph = result.graph
    assert graph.has_edge("shop.checkout", "shop.cart")
    assert graph.has_edge("shop.cart", "shop.inventory")
    assert graph["shop.cart"]["shop.inventory"]["evidence"][0]["line"] == 1
    assert graph.has_edge("shop.payment", "shop.invoice")
    assert graph.has_edge("shop.invoice", "shop.payment")
    assert "decimal" not in graph
    assert any(x["target"] == "decimal" and x["kind"] == "external_or_unresolved" for x in result.unresolved_imports)
    impact = impact_for(graph, "shop.inventory")
    assert impact.direct_dependents == ("shop.cart",)
    assert impact.transitive_dependents == ("shop.checkout",)
    assert impact.distances == {"shop.cart": 1, "shop.checkout": 2}
    assert impact_for(graph, "shop.payment").circular_with == ("shop.invoice",)
    assert result.candidates and all(c.potentially_affected for c in result.candidates)


def test_exclusions_syntax_and_src_layout(tmp_path):
    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "src" / "pkg" / "__init__.py").write_text("")
    (tmp_path / "src" / "pkg" / "good.py").write_text("from . import other\n")
    (tmp_path / "src" / "pkg" / "other.py").write_text("pass\n")
    (tmp_path / "broken.py").write_text("def broken(:\n")
    for excluded in (".venv", ".git", "__pycache__", "build", "dist", "generated"):
        (tmp_path / excluded).mkdir()
        (tmp_path / excluded / "ignored.py").write_text("pass")
    result = analyze_repository(tmp_path)
    assert set(result.modules) == {"pkg", "pkg.good", "pkg.other"}
    assert result.graph.has_edge("pkg.good", "pkg.other")
    assert any("broken.py: SyntaxError" in w for w in result.warnings)


def test_ambiguous_module_ids_do_not_create_edges(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "x.py").write_text("pass")
    (tmp_path / "src" / "x.py").write_text("pass")
    (tmp_path / "user.py").write_text("import x")
    result = analyze_repository(tmp_path)
    assert "x" not in result.modules
    assert any("Ambiguous module x" in w for w in result.warnings)
    assert any(i["kind"] == "ambiguous" for i in result.unresolved_imports)


@pytest.mark.parametrize("url", ["file:///tmp/x", "https://github.com/a/../x", "https://evil.com/a/b", "https://github.com/a/b?x=1", "https://user@github.com/a/b"])
def test_reject_invalid_github_urls(url):
    with pytest.raises(ValueError):
        clone_github(url)


def test_controlled_source_reads(tmp_path):
    (tmp_path / "a.py").write_text("print('safe to read')", encoding="utf-8")
    assert "safe to read" in read_source(tmp_path, "a.py")
    with pytest.raises(ValueError):
        read_source(tmp_path, "../outside.py")
    with pytest.raises(ValueError):
        read_source(tmp_path, "a.py", max_bytes=2)


def test_multiple_imports_report_each_unresolved(tmp_path):
    (tmp_path / "internal.py").write_text("pass")
    (tmp_path / "consumer.py").write_text("import internal, outside_library\n")
    result = analyze_repository(tmp_path)
    assert result.graph.has_edge("consumer", "internal")
    assert any(i["target"] == "outside_library" for i in result.unresolved_imports)


def test_clone_uses_validated_destination_and_disables_prompts(tmp_path, monkeypatch):
    from changeimpact_forge.ingestion import repository
    monkeypatch.setattr(repository, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(repository, "CLONE_ROOT", tmp_path / "data" / "clones")
    calls = []
    def fake_clone(url, destination, **kwargs):
        calls.append((url, destination, kwargs))
        destination.mkdir()
    monkeypatch.setattr(repository.Repo, "clone_from", fake_clone)
    repo = clone_github("https://github.com/example/shop.git")
    assert repo.name == "shop"
    assert repo.root == tmp_path / "data" / "clones" / "example--shop"
    assert calls[0][0] == "https://github.com/example/shop.git"
    assert calls[0][2]["env"]["GIT_TERMINAL_PROMPT"] == "0"
    with pytest.raises(FileExistsError):
        clone_github("https://github.com/example/shop")


def test_local_repository_does_not_inherit_parent_git(tmp_path):
    repo = open_local(tmp_path)
    assert repo.root == tmp_path.resolve()
    assert repo.commit_sha is None


def test_symlink_is_not_discovered_or_read(tmp_path):
    (tmp_path / "real.py").write_text("pass")
    try:
        (tmp_path / "link.py").symlink_to(tmp_path / "real.py")
    except OSError as exc:
        pytest.skip(f"Creating symlinks is unavailable: {exc}")
    assert Path("link.py") not in discover_python(tmp_path)
    with pytest.raises(ValueError):
        read_source(tmp_path, "link.py")
