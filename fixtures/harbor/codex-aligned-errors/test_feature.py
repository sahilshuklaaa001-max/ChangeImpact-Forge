import inspect
import io
import click
import click.formatting as formatting
import pytest

def api():
    if "align_multiline" not in inspect.signature(click.ClickException.show).parameters or not hasattr(formatting, "prefix_message_lines"):
        pytest.fail("aligned error reporting API is missing")

def test_multiline_and_default():
    api(); out = io.StringIO()
    click.ClickException("first\nsecond").show(out, align_multiline=True)
    assert out.getvalue() == "Error: first\n       second\n"
    out = io.StringIO(); click.ClickException("first\nsecond").show(out)
    assert out.getvalue() == "Error: first\nsecond\n"

def test_blank_trailing_and_empty():
    api(); out = io.StringIO()
    click.ClickException("a\n\nb\n").show(out, align_multiline=True)
    assert out.getvalue() == "Error: a\n       \n       b\n       \n"
    out = io.StringIO(); click.ClickException("").show(out, align_multiline=True)
    assert out.getvalue() == "Error: \n"

def test_stderr_and_override(capsys):
    api()
    class Custom(click.ClickException):
        def format_message(self):
            return "custom\nline"
    Custom("ignored").show(align_multiline=True)
    assert capsys.readouterr().err == "Error: custom\n       line\n"

def test_reusable_formatter():
    api()
    assert formatting.prefix_message_lines("a\nb\n", ">>") == ">>a\n  b\n  "
    assert formatting.prefix_message_lines("", "!") == "!"
    assert formatting.prefix_message_lines("a\nb", "") == "a\nb"


def test_color_handling():
    api()
    for enabled, expected in [(True, "\x1b[31mred\x1b[0m"), (False, "red")]:
        with click.Context(click.Command("cmd"), color=enabled).scope():
            error = click.ClickException("\x1b[31mred\x1b[0m\nnext")
        out = io.StringIO(); error.show(out, align_multiline=True)
        assert out.getvalue() == "Error: " + expected + "\n       next\n"
