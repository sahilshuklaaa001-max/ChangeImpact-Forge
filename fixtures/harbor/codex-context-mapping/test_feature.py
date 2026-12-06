import click
import click.globals as globals_module
import pytest
from collections import UserDict

def api():
    if not hasattr(click.Context, "find_mapping_value") or not hasattr(globals_module, "get_context_mapping_value"):
        pytest.fail("context mapping lookup API is missing")
    return globals_module.get_context_mapping_value

def contexts():
    parent = click.Context(click.Command("parent"), obj=UserDict({"x": "parent", "z": 0}))
    child = click.Context(click.Command("child"), parent=parent, obj={"x": None})
    return parent, child

def test_nearest_and_false_values():
    api(); parent, child = contexts()
    assert child.find_mapping_value("x", "fallback") is None
    assert child.find_mapping_value("z", "fallback") == 0
    assert parent.obj == {"x": "parent", "z": 0} and child.obj == {"x": None}

def test_default_and_nonmapping():
    api(); parent, child = contexts(); child.obj = object()
    assert child.find_mapping_value("x") == "parent"
    assert child.find_mapping_value("absent") is None
    assert child.find_mapping_value("absent", "fallback") == "fallback"

def test_active_context_and_scope():
    lookup = api(); parent, child = contexts()
    with parent.scope():
        assert lookup("x") == "parent"
        with child.scope():
            assert lookup("x", "fallback") is None
            assert lookup("z") == 0
            assert lookup("missing", "fallback") == "fallback"
        assert lookup("x") == "parent"

def test_no_active_context():
    lookup = api()
    with pytest.raises(RuntimeError, match="no active click context"):
        lookup("x")
