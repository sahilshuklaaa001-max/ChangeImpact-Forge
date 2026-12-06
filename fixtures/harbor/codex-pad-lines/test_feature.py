import inspect
import pytest
from click.formatting import wrap_text

def wrapped(*args, **kwargs):
    if "pad_lines" not in inspect.signature(wrap_text).parameters:
        pytest.fail("wrap_text lacks the requested pad_lines feature")
    return wrap_text(*args, **kwargs)

def test_padding_multiline():
    assert wrapped("one two three", width=7, pad_lines=True) == "one two\nthree  "

def test_padding_ansi_and_indent():
    assert wrapped("\x1b[31mred\x1b[0m", width=6, initial_indent=">", pad_lines=True) == ">\x1b[31mred\x1b[0m  "

def test_padding_empty():
    assert wrapped("", width=8, pad_lines=True) == ""

def test_padding_preserves_paragraph_separator():
    assert wrapped("a\n\nb", width=3, preserve_paragraphs=True, pad_lines=True) == "a  \n\nb  "
