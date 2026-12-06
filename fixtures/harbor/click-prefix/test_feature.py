"""Reviewed engineering fixture for the Click prefix task."""
import inspect
import io

import click
import pytest


def require_prefix(function):
    if "prefix" not in inspect.signature(function).parameters:
        pytest.fail(f"{function.__name__} does not support the required prefix")


def test_echo_prefix():
    require_prefix(click.echo)
    output = io.StringIO()
    click.echo("hello", file=output, prefix="INFO: ", nl=False)
    assert output.getvalue() == "INFO: hello"


def test_echo_prefix_bytes():
    require_prefix(click.echo)
    output = io.BytesIO()
    click.echo(b"data", file=output, prefix="✓ ")
    assert output.getvalue() == "✓ ".encode() + b"data\n"


def test_secho_prefix():
    require_prefix(click.secho)
    output = io.StringIO()
    click.secho("hello", file=output, prefix="INFO: ", fg="red", color=True)
    assert output.getvalue() == "INFO: \x1b[31mhello\x1b[0m\n"


def test_secho_prefix_bytes():
    require_prefix(click.secho)
    output = io.BytesIO()
    click.secho(b"data", file=output, prefix="X: ")
    assert output.getvalue() == b"X: data\n"
