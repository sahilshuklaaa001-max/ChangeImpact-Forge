import click
import click.shell_completion as completion
import pytest

def choice(*args, **kwargs):
    import inspect
    if "completion_match" not in inspect.signature(click.Choice).parameters:
        pytest.fail("Choice lacks completion_match")
    return click.Choice(*args, **kwargs)

def values(kind, fragment):
    ctx = click.Context(click.Command("cmd"))
    option = click.Option(["--item"], type=kind)
    items = kind.shell_complete(ctx, option, fragment)
    assert all(isinstance(item, completion.CompletionItem) and item.type == "plain"
               and item.help is None for item in items)
    return [item.value for item in items]

def test_prefix_and_substring():
    assert values(choice(["Alpha", "xAlpha", "Beta"]), "A") == ["Alpha"]
    kind = choice(["Alpha", "xAlpha", "Beta"], completion_match="substring")
    assert values(kind, "Alpha") == ["Alpha", "xAlpha"]
    assert values(kind, "") == ["Alpha", "xAlpha", "Beta"]
    assert values(kind, "zzz") == []

def test_case_sensitivity_and_order():
    kind = choice(["Alpha", "xalpha", "Beta"], case_sensitive=False, completion_match="substring")
    assert values(kind, "LPH") == ["alpha", "xalpha"]
    kind = choice(["Alpha", "xalpha"], completion_match="substring")
    assert values(kind, "lph") == ["Alpha", "xalpha"]
    assert values(kind, "LPH") == []

def test_invalid_mode_and_conversion():
    with pytest.raises(ValueError):
        choice(["alpha"], completion_match="suffix")
    kind = choice(["alpha", "beta"], completion_match="substring")
    assert kind.convert("alpha", None, None) == "alpha"
    with pytest.raises(click.BadParameter):
        kind.convert("lph", None, None)

def test_matching_helper():
    choice(["a"], completion_match="substring")
    assert completion.match_choice_completion("Alpha", "ph", "substring", True)
    assert not completion.match_choice_completion("Alpha", "ph", "prefix", True)
    assert completion.match_choice_completion("Alpha", "PH", "substring", False)
    with pytest.raises(ValueError):
        completion.match_choice_completion("a", "a", "bad", True)
