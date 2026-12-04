from dataclasses import asdict, replace
import json
from pathlib import Path

import pytest

from changeimpact_forge import analyze_repository
from changeimpact_forge.integration.adapter import SourcePolicy, SourceReader, prepare_request

FIXTURE = Path(__file__).parent / "fixtures" / "shopping"


def test_request_preserves_analysis_and_contains_no_source_or_absolute_workspace():
    analysis = analyze_repository(FIXTURE)
    analysis.warnings.append("analysis warning")
    request = prepare_request(analysis, "shop.inventory")
    assert request.schema_version == "0.1-draft"
    assert request.selected_candidate == "shop.inventory"
    assert "workspace_reference" not in request.repository
    assert all("source_code" not in module for module in request.modules)
    edge = next(e for e in request.dependencies if e["from"] == "shop.cart" and e["to"] == "shop.inventory")
    assert edge["evidence"][0]["line"] == 1
    candidate = next(c for c in request.candidates if c["module"] == "shop.inventory")
    assert candidate["distances"]["shop.checkout"] == 2
    assert candidate["rank"] > 0 and "structural_impact" in candidate["scores"]
    assert any(c["circular_with"] for c in request.candidates)
    assert request.warnings == ("analysis_warning",)
    assert any(issue["kind"] == "external_or_unresolved" for issue in request.unresolved_imports)


def test_request_omits_source_snippets_and_private_diagnostics():
    analysis = analyze_repository(FIXTURE)
    marker = "PRIVATE_SOURCE_CONTENT_SENTINEL"
    module = analysis.modules["shop.cart"]
    cls = module.symbols[0]
    method = replace(cls.methods[0], signature=marker)
    analysis.modules["shop.cart"] = replace(module, symbols=(replace(cls, methods=(method,)),))
    analysis.graph["shop.cart"]["shop.inventory"]["evidence"][0]["statement"] = marker
    analysis.candidates[0] = replace(analysis.candidates[0], explanation=(marker,))
    analysis.warnings.append(marker)
    analysis.unresolved_imports.append({"source": "shop.cart", "line": 1, "kind": "external_or_unresolved", "statement": marker, "target": marker})
    request = prepare_request(analysis, "shop.inventory")
    assert marker not in repr(request)
    assert marker not in json.dumps(asdict(request))


def test_request_rejects_unknown_candidate_and_unsafe_paths():
    analysis = analyze_repository(FIXTURE)
    with pytest.raises(ValueError):
        prepare_request(analysis, "missing")
    analysis.modules["shop.cart"] = replace(analysis.modules["shop.cart"], path="../outside.py")
    with pytest.raises(ValueError):
        prepare_request(analysis, "shop.inventory")
    assert SourceReader(analysis).read("shop.cart").reason == "invalid_path"


@pytest.mark.parametrize("path", ["C:/outside.py", "/outside.py", "..\\outside.py", "a/../../b.py"])
def test_source_reader_rejects_cross_platform_paths(path):
    analysis = analyze_repository(FIXTURE)
    analysis.modules["shop.cart"] = replace(analysis.modules["shop.cart"], path=path)
    assert SourceReader(analysis).read("shop.cart").reason == "invalid_path"


def test_source_states_limits_and_changed_detection(tmp_path):
    (tmp_path / "empty.py").write_text("", encoding="utf-8")
    (tmp_path / "full.py").write_text("abcd", encoding="utf-8")
    (tmp_path / "other.py").write_text("12", encoding="utf-8")
    (tmp_path / "oversized.py").write_text("123456", encoding="utf-8")
    analysis = analyze_repository(tmp_path)
    reader = SourceReader(analysis, SourcePolicy(max_file_bytes=4, max_total_bytes=6))
    assert reader.read("empty").status == "empty"
    truncated = reader.read("oversized")
    assert (truncated.status, truncated.content, reader.used_bytes) == ("truncated", None, 0)
    assert (reader.read("full").status, reader.used_bytes) == ("complete", 4)
    assert (reader.read("other").status, reader.used_bytes) == ("complete", 6)
    assert reader.read("full").reason == "total_budget_exhausted"
    (tmp_path / "full.py").write_text("changed", encoding="utf-8")
    assert SourceReader(analysis).read("full").status == "changed"
    (tmp_path / "other.py").unlink()
    assert SourceReader(analysis).read("other").status == "unavailable"
    assert SourceReader(analysis).read("unknown").reason == "unknown_module"


def test_read_calls_never_exceed_remaining_budget(tmp_path, monkeypatch):
    (tmp_path / "a.py").write_text("abcd", encoding="utf-8")
    (tmp_path / "b.py").write_text("123", encoding="utf-8")
    analysis = analyze_repository(tmp_path)
    reader = SourceReader(analysis, SourcePolicy(max_file_bytes=4, max_total_bytes=4))
    calls = []
    original = Path.open
    class Observed:
        def __init__(self, stream): self.stream = stream
        def __enter__(self): return self
        def __exit__(self, *args): return self.stream.__exit__(*args)
        def fileno(self): return self.stream.fileno()
        def read(self, size):
            calls.append(size)
            return self.stream.read(size)
    monkeypatch.setattr(Path, "open", lambda path, *args, **kwargs: Observed(original(path, *args, **kwargs)))
    assert reader.read("a").status == "complete"
    assert reader.read("b").status == "truncated"
    assert calls == [4]


def test_changed_read_consumes_budget(tmp_path):
    (tmp_path / "m.py").write_text("abcd", encoding="utf-8")
    analysis = analyze_repository(tmp_path)
    (tmp_path / "m.py").write_text("wxyz", encoding="utf-8")
    reader = SourceReader(analysis, SourcePolicy(max_file_bytes=4, max_total_bytes=4))
    assert reader.read("m").status == "changed"
    assert reader.used_bytes == 4


def test_complete_source_and_missing_snapshot(tmp_path):
    (tmp_path / "m.py").write_text("value = 1\n", encoding="utf-8")
    analysis = analyze_repository(tmp_path)
    assert SourceReader(analysis).read("m").status == "complete"
    analysis.modules["m"] = replace(analysis.modules["m"], source_sha256=None)
    assert SourceReader(analysis).read("m").reason == "snapshot_missing"


def test_symlink_rejected_without_creating_symlink(tmp_path, monkeypatch):
    (tmp_path / "m.py").write_text("pass\n", encoding="utf-8")
    analysis = analyze_repository(tmp_path)
    original = Path.is_symlink
    monkeypatch.setattr(Path, "is_symlink", lambda path: path.name == "m.py" or original(path))
    assert SourceReader(analysis).read("m").reason == "read_failed"


@pytest.mark.parametrize("file_limit,total_limit", [(0, 1), (1, 0), (1_000_001, 1)])
def test_invalid_source_limits(file_limit, total_limit):
    with pytest.raises(ValueError):
        SourcePolicy(file_limit, total_limit)
