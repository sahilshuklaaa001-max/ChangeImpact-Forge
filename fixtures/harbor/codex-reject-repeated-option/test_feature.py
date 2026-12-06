import click
from click.testing import CliRunner

def invoke(arguments, **settings):
    @click.command()
    @click.option("--item", "-i", reject_repeated=True, **settings)
    def cmd(item):
        click.echo(str(item))
    return CliRunner().invoke(cmd, arguments)

def test_duplicate_value_aliases():
    result = invoke(["--item", "a", "-i", "b"])
    assert result.exit_code == 2 and "may not be repeated" in result.output

def test_single_value():
    result = invoke(["--item", "a"])
    assert result.exit_code == 0 and result.output == "a\n"

def test_duplicate_multiple():
    result = invoke(["-i", "a", "-i", "b"], multiple=True)
    assert result.exit_code == 2 and "may not be repeated" in result.output

def test_duplicate_count():
    result = invoke(["-ii"], count=True)
    assert result.exit_code == 2 and "may not be repeated" in result.output

def test_opposite_boolean_forms():
    @click.command()
    @click.option("--enabled/--disabled", reject_repeated=True)
    def cmd(enabled):
        click.echo(str(enabled))
    runner = CliRunner()
    assert runner.invoke(cmd, ["--enabled"]).output == "True\n"
    result = runner.invoke(cmd, ["--enabled", "--disabled"])
    assert result.exit_code == 2 and "may not be repeated" in result.output

def test_environment_does_not_count_as_command_line_occurrence():
    @click.command()
    @click.option("--item", envvar="TASK02_ITEM", reject_repeated=True)
    def cmd(item):
        click.echo(item)
    runner = CliRunner()
    assert runner.invoke(cmd, [], env={"TASK02_ITEM": "env"}).output == "env\n"
    result = runner.invoke(cmd, ["--item", "cli"], env={"TASK02_ITEM": "env"})
    assert result.exit_code == 0 and result.output == "cli\n"
