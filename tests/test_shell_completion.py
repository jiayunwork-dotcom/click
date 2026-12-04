import io
import threading
import warnings

import pytest

import click
import click.shell_completion
from click.core import Argument
from click.core import Command
from click.core import Group
from click.core import Option
from click.core import ParameterSource
from click.exceptions import FileError
from click.shell_completion import add_completion_class
from click.shell_completion import CompletionItem
from click.shell_completion import ShellComplete
from click.types import _CompletionFile
from click.types import Choice
from click.types import File
from click.types import Path


def _get_completions(cli, args, incomplete):
    comp = ShellComplete(cli, {}, cli.name, "_CLICK_COMPLETE")
    return comp.get_completions(args, incomplete)


def _get_words(cli, args, incomplete):
    return [c.value for c in _get_completions(cli, args, incomplete)]


def test_command():
    cli = Command("cli", params=[Option(["-t", "--test"])])
    assert _get_words(cli, [], "") == []
    assert _get_words(cli, [], "-") == ["-t", "--test", "--help"]
    assert _get_words(cli, [], "--") == ["--test", "--help"]
    assert _get_words(cli, [], "--t") == ["--test"]
    # -t has been seen, so --test isn't suggested
    assert _get_words(cli, ["-t", "a"], "-") == ["--help"]


def test_group():
    cli = Group("cli", params=[Option(["-a"])], commands=[Command("x"), Command("y")])
    assert _get_words(cli, [], "") == ["x", "y"]
    assert _get_words(cli, [], "-") == ["-a", "--help"]


@pytest.mark.parametrize(
    ("args", "word", "expect"),
    [
        ([], "", ["get"]),
        (["get"], "", ["full"]),
        (["get", "full"], "", ["data"]),
        (["get", "full"], "-", ["--verbose", "--help"]),
        (["get", "full", "data"], "", []),
        (["get", "full", "data"], "-", ["-a", "--help"]),
    ],
)
def test_nested_group(args: list[str], word: str, expect: list[str]) -> None:
    cli = Group(
        "cli",
        commands=[
            Group(
                "get",
                commands=[
                    Group(
                        "full",
                        params=[Option(["--verbose"])],
                        commands=[Command("data", params=[Option(["-a"])])],
                    )
                ],
            )
        ],
    )
    assert _get_words(cli, args, word) == expect


def test_group_command_same_option():
    cli = Group(
        "cli", params=[Option(["-a"])], commands=[Command("x", params=[Option(["-a"])])]
    )
    assert _get_words(cli, [], "-") == ["-a", "--help"]
    assert _get_words(cli, ["-a", "a"], "-") == ["--help"]
    assert _get_words(cli, ["-a", "a", "x"], "-") == ["-a", "--help"]
    assert _get_words(cli, ["-a", "a", "x", "-a", "a"], "-") == ["--help"]


def test_chained():
    cli = Group(
        "cli",
        chain=True,
        commands=[
            Command("set", params=[Option(["-y"])]),
            Command("start"),
            Group("get", commands=[Command("full")]),
        ],
    )
    assert _get_words(cli, [], "") == ["get", "set", "start"]
    assert _get_words(cli, [], "s") == ["set", "start"]
    assert _get_words(cli, ["set", "start"], "") == ["get"]
    # subcommands and parent subcommands
    assert _get_words(cli, ["get"], "") == ["full", "set", "start"]
    assert _get_words(cli, ["get", "full"], "") == ["set", "start"]
    assert _get_words(cli, ["get"], "s") == ["set", "start"]


def test_help_option():
    cli = Group("cli", commands=[Command("with"), Command("no", add_help_option=False)])
    assert _get_words(cli, ["with"], "--") == ["--help"]
    assert _get_words(cli, ["no"], "--") == []


def test_argument_order():
    cli = Command(
        "cli",
        params=[
            Argument(["plain"]),
            Argument(["c1"], type=Choice(["a1", "a2", "b"])),
            Argument(["c2"], type=Choice(["c1", "c2", "d"])),
        ],
    )
    # first argument has no completions
    assert _get_words(cli, [], "") == []
    assert _get_words(cli, [], "a") == []
    # first argument filled, now completion can happen
    assert _get_words(cli, ["x"], "a") == ["a1", "a2"]
    assert _get_words(cli, ["x", "b"], "d") == ["d"]


def test_argument_default():
    cli = Command(
        "cli",
        add_help_option=False,
        params=[
            Argument(["a"], type=Choice(["a"]), default="a"),
            Argument(["b"], type=Choice(["b"]), default="b"),
        ],
    )
    assert _get_words(cli, [], "") == ["a"]
    assert _get_words(cli, ["a"], "b") == ["b"]
    # ignore type validation
    assert _get_words(cli, ["x"], "b") == ["b"]


def test_type_choice():
    cli = Command("cli", params=[Option(["-c"], type=Choice(["a1", "a2", "b"]))])
    assert _get_words(cli, ["-c"], "") == ["a1", "a2", "b"]
    assert _get_words(cli, ["-c"], "a") == ["a1", "a2"]
    assert _get_words(cli, ["-c"], "a2") == ["a2"]


def test_choice_special_characters():
    cli = Command("cli", params=[Option(["-c"], type=Choice(["!1", "!2", "+3"]))])
    assert _get_words(cli, ["-c"], "") == ["!1", "!2", "+3"]
    assert _get_words(cli, ["-c"], "!") == ["!1", "!2"]
    assert _get_words(cli, ["-c"], "!2") == ["!2"]


def test_choice_conflicting_prefix():
    cli = Command(
        "cli",
        params=[
            Option(["-c"], type=Choice(["!1", "!2", "+3"])),
            Option(["+p"], is_flag=True),
        ],
    )
    assert _get_words(cli, ["-c"], "") == ["!1", "!2", "+3"]
    assert _get_words(cli, ["-c"], "+") == ["+p"]


def test_option_count():
    cli = Command("cli", params=[Option(["-c"], count=True)])
    assert _get_words(cli, ["-c"], "") == []
    assert _get_words(cli, ["-c"], "-") == ["--help"]


def test_option_optional():
    cli = Command(
        "cli",
        add_help_option=False,
        params=[
            Option(["--name"], is_flag=False, flag_value="value"),
            Option(["--flag"], is_flag=True),
        ],
    )
    assert _get_words(cli, ["--name"], "") == []
    assert _get_words(cli, ["--name"], "-") == ["--flag"]
    assert _get_words(cli, ["--name", "--flag"], "-") == []


@pytest.mark.parametrize(
    ("type", "expect"),
    [(File(), "file"), (Path(), "file"), (Path(file_okay=False), "dir")],
)
def test_path_types(type, expect):
    cli = Command("cli", params=[Option(["-f"], type=type)])
    out = _get_completions(cli, ["-f"], "ab")
    assert len(out) == 1
    c = out[0]
    assert c.value == "ab"
    assert c.type == expect


def test_absolute_path():
    cli = Command("cli", params=[Option(["-f"], type=Path())])
    out = _get_completions(cli, ["-f"], "/ab")
    assert len(out) == 1
    c = out[0]
    assert c.value == "/ab"


def test_option_flag():
    cli = Command(
        "cli",
        add_help_option=False,
        params=[
            Option(["--on/--off"]),
            Argument(["a"], type=Choice(["a1", "a2", "b"])),
        ],
    )
    assert _get_words(cli, [], "--") == ["--on", "--off"]
    # flag option doesn't take value, use choice argument
    assert _get_words(cli, ["--on"], "a") == ["a1", "a2"]


def test_option_custom():
    def custom(ctx, param, incomplete):
        return [incomplete.upper()]

    cli = Command(
        "cli",
        params=[
            Argument(["x"]),
            Argument(["y"]),
            Argument(["z"], shell_complete=custom),
        ],
    )
    assert _get_words(cli, ["a", "b"], "") == [""]
    assert _get_words(cli, ["a", "b"], "c") == ["C"]


def test_option_multiple():
    cli = Command(
        "type",
        params=[Option(["-m"], type=Choice(["a", "b"]), multiple=True), Option(["-f"])],
    )
    assert _get_words(cli, ["-m"], "") == ["a", "b"]
    assert "-m" in _get_words(cli, ["-m", "a"], "-")
    assert _get_words(cli, ["-m", "a", "-m"], "") == ["a", "b"]
    # used single options aren't suggested again
    assert "-c" not in _get_words(cli, ["-c", "f"], "-")


def test_option_nargs():
    cli = Command("cli", params=[Option(["-c"], type=Choice(["a", "b"]), nargs=2)])
    assert _get_words(cli, ["-c"], "") == ["a", "b"]
    assert _get_words(cli, ["-c", "a"], "") == ["a", "b"]
    assert _get_words(cli, ["-c", "a", "b"], "") == []


def test_argument_nargs():
    cli = Command(
        "cli",
        params=[
            Argument(["x"], type=Choice(["a", "b"]), nargs=2),
            Argument(["y"], type=Choice(["c", "d"]), nargs=-1),
            Option(["-z"]),
        ],
    )
    assert _get_words(cli, [], "") == ["a", "b"]
    assert _get_words(cli, ["a"], "") == ["a", "b"]
    assert _get_words(cli, ["a", "b"], "") == ["c", "d"]
    assert _get_words(cli, ["a", "b", "c"], "") == ["c", "d"]
    assert _get_words(cli, ["a", "b", "c", "d"], "") == ["c", "d"]
    assert _get_words(cli, ["a", "-z", "1"], "") == ["a", "b"]
    assert _get_words(cli, ["a", "-z", "1", "b"], "") == ["c", "d"]


def test_double_dash():
    cli = Command(
        "cli",
        add_help_option=False,
        params=[
            Option(["--opt"]),
            Argument(["name"], type=Choice(["name", "--", "-o", "--opt"])),
        ],
    )
    assert _get_words(cli, [], "-") == ["--opt"]
    assert _get_words(cli, ["value"], "-") == ["--opt"]
    assert _get_words(cli, [], "") == ["name", "--", "-o", "--opt"]
    assert _get_words(cli, ["--"], "") == ["name", "--", "-o", "--opt"]


def test_hidden():
    cli = Group(
        "cli",
        commands=[
            Command(
                "hidden",
                add_help_option=False,
                hidden=True,
                params=[
                    Option(["-a"]),
                    Option(["-b"], type=Choice(["a", "b"]), hidden=True),
                ],
            )
        ],
    )
    assert "hidden" not in _get_words(cli, [], "")
    assert "hidden" not in _get_words(cli, [], "hidden")
    assert _get_words(cli, ["hidden"], "-") == ["-a"]
    assert _get_words(cli, ["hidden", "-b"], "") == ["a", "b"]


def test_add_different_name():
    cli = Group("cli", commands={"renamed": Command("original")})
    words = _get_words(cli, [], "")
    assert "renamed" in words
    assert "original" not in words


def test_completion_item_data():
    c = CompletionItem("test", a=1)
    assert c.a == 1
    assert c.b is None


@pytest.fixture()
def _patch_for_completion(monkeypatch):
    monkeypatch.setattr(
        "click.shell_completion.BashComplete._check_version", lambda self: True
    )


@pytest.mark.parametrize("shell", ["bash", "zsh", "fish"])
@pytest.mark.usefixtures("_patch_for_completion")
def test_full_source(runner, shell):
    cli = Group("cli", commands=[Command("a"), Command("b")])
    result = runner.invoke(cli, env={"_CLI_COMPLETE": f"{shell}_source"})
    assert f"_CLI_COMPLETE={shell}_complete" in result.output


@pytest.mark.parametrize(
    ("shell", "env", "expect"),
    [
        ("bash", {"COMP_WORDS": "", "COMP_CWORD": "0"}, "plain,a\nplain,b\n"),
        ("bash", {"COMP_WORDS": "a b", "COMP_CWORD": "1"}, "plain,b\n"),
        ("zsh", {"COMP_WORDS": "", "COMP_CWORD": "0"}, "plain\na\n_\nplain\nb\nbee\n"),
        ("zsh", {"COMP_WORDS": "a b", "COMP_CWORD": "1"}, "plain\nb\nbee\n"),
        ("fish", {"COMP_WORDS": "", "COMP_CWORD": ""}, "plain,a\nplain,b\tbee\n"),
        ("fish", {"COMP_WORDS": "a b", "COMP_CWORD": "b"}, "plain,b\tbee\n"),
    ],
)
@pytest.mark.usefixtures("_patch_for_completion")
def test_full_complete(runner, shell, env, expect):
    cli = Group("cli", commands=[Command("a"), Command("b", help="bee")])
    env["_CLI_COMPLETE"] = f"{shell}_complete"
    result = runner.invoke(cli, env=env)
    assert result.output == expect


@pytest.mark.usefixtures("_patch_for_completion")
def test_context_settings(runner):
    def complete(ctx, param, incomplete):
        return ctx.obj["choices"]

    cli = Command("cli", params=[Argument("x", shell_complete=complete)])
    result = runner.invoke(
        cli,
        obj={"choices": ["a", "b"]},
        env={"COMP_WORDS": "", "COMP_CWORD": "0", "_CLI_COMPLETE": "bash_complete"},
    )
    assert result.output == "plain,a\nplain,b\n"


@pytest.mark.parametrize(("value", "expect"), [(False, ["Au", "al"]), (True, ["al"])])
def test_choice_case_sensitive(value, expect):
    cli = Command(
        "cli",
        params=[Option(["-a"], type=Choice(["Au", "al", "Bc"], case_sensitive=value))],
    )
    completions = _get_words(cli, ["-a"], "a")
    assert completions == expect


@pytest.fixture()
def _restore_available_shells(tmpdir):
    prev_available_shells = click.shell_completion._available_shells.copy()
    click.shell_completion._available_shells.clear()
    yield
    click.shell_completion._available_shells.clear()
    click.shell_completion._available_shells.update(prev_available_shells)


@pytest.mark.usefixtures("_restore_available_shells")
def test_add_completion_class():
    # At first, "mysh" is not in available shells
    assert "mysh" not in click.shell_completion._available_shells

    class MyshComplete(ShellComplete):
        name = "mysh"
        source_template = "dummy source"

    # "mysh" still not in available shells because it is not registered
    assert "mysh" not in click.shell_completion._available_shells

    # Adding a completion class should return that class
    assert add_completion_class(MyshComplete) is MyshComplete

    # Now, "mysh" is finally in available shells
    assert "mysh" in click.shell_completion._available_shells
    assert click.shell_completion._available_shells["mysh"] is MyshComplete


@pytest.mark.usefixtures("_restore_available_shells")
def test_add_completion_class_with_name():
    # At first, "mysh" is not in available shells
    assert "mysh" not in click.shell_completion._available_shells
    assert "not_mysh" not in click.shell_completion._available_shells

    class MyshComplete(ShellComplete):
        name = "not_mysh"
        source_template = "dummy source"

    # "mysh" and "not_mysh" are still not in available shells because
    # it is not registered yet
    assert "mysh" not in click.shell_completion._available_shells
    assert "not_mysh" not in click.shell_completion._available_shells

    # Adding a completion class should return that class.
    # Because we are using the "name" parameter, the name isn't taken
    # from the class.
    assert add_completion_class(MyshComplete, name="mysh") is MyshComplete

    # Now, "mysh" is finally in available shells
    assert "mysh" in click.shell_completion._available_shells
    assert "not_mysh" not in click.shell_completion._available_shells
    assert click.shell_completion._available_shells["mysh"] is MyshComplete


@pytest.mark.usefixtures("_restore_available_shells")
def test_add_completion_class_decorator():
    # At first, "mysh" is not in available shells
    assert "mysh" not in click.shell_completion._available_shells

    @add_completion_class
    class MyshComplete(ShellComplete):
        name = "mysh"
        source_template = "dummy source"

    # Using `add_completion_class` as a decorator adds the new shell immediately
    assert "mysh" in click.shell_completion._available_shells
    assert click.shell_completion._available_shells["mysh"] is MyshComplete


# Don't make the ResourceWarning give an error
@pytest.mark.filterwarnings("default")
def test_files_closed(runner) -> None:
    with runner.isolated_filesystem():
        config_file = "foo.txt"
        with open(config_file, "w") as f:
            f.write("bar")

        @click.group()
        @click.option(
            "--config-file",
            default=config_file,
            type=click.File(mode="r"),
        )
        @click.pass_context
        def cli(ctx, config_file):
            pass

        with warnings.catch_warnings(record=True) as current_warnings:
            assert not current_warnings, "There should be no warnings to start"
            _get_completions(cli, args=[], incomplete="")
            assert not current_warnings, "There should be no warnings after either"


# --- writable File parameters must not touch real files during completion ---


WRITABLE_MODES = ["w", "a", "x", "w+", "a+", "x+", "r+", "wb", "ab", "w+b", "r+b"]


def _writable_cli(
    mode: str, *, lazy: bool | None = None, atomic: bool = False
) -> Command:
    return Command(
        "cli",
        params=[
            Option(["--out"], type=File(mode, lazy=lazy, atomic=atomic)),
            Argument(["name"], type=Choice(["a", "b"])),
        ],
    )


@pytest.mark.parametrize("mode", WRITABLE_MODES)
def test_writable_file_not_opened(tmp_path, mode):
    target = tmp_path / "report.txt"
    target.write_text("existing report")
    missing = tmp_path / "missing.txt"

    completions = _get_completions(_writable_cli(mode), ["--out", str(target)], "a")

    assert [c.value for c in completions] == ["a"]
    # An existing file keeps its bytes; completion never replaces it.
    assert target.read_text() == "existing report"
    # A missing path is not created.
    assert not missing.exists()
    _get_completions(_writable_cli(mode), ["--out", str(missing)], "a")
    assert not missing.exists()


@pytest.mark.parametrize("mode", WRITABLE_MODES)
def test_writable_file_lazy_and_non_lazy(tmp_path, mode):
    target = tmp_path / "report.txt"
    target.write_text("existing")

    for lazy in (True, False):
        target.write_text("existing")
        cli = _writable_cli(mode, lazy=lazy)
        _get_completions(cli, ["--out", str(target)], "a")
        assert target.read_text() == "existing"


@pytest.mark.parametrize("atomic", [False, True])
def test_writable_atomic_file_no_tmp_or_replace(tmp_path, atomic):
    target = tmp_path / "report.txt"
    target.write_text("existing")

    _get_completions(
        _writable_cli("w", atomic=atomic, lazy=False), ["--out", str(target)], "a"
    )

    assert target.read_text() == "existing"
    assert list(tmp_path.iterdir()) == [target]


def test_writable_argument_not_opened(tmp_path):
    target = tmp_path / "report.txt"
    target.write_text("existing")
    cli = Command("cli", params=[Argument(["out"], type=File("w", lazy=False))])

    _get_completions(cli, [str(target)], "")

    assert target.read_text() == "existing"


def test_writable_file_default_not_opened(tmp_path):
    target = tmp_path / "default.txt"
    target.write_text("default report")
    cli = Command(
        "cli",
        add_help_option=False,
        params=[Option(["--out"], type=File("w", lazy=False), default=str(target))],
    )

    _get_completions(cli, [], "")

    assert target.read_text() == "default report"


def test_writable_file_default_map_not_opened(tmp_path):
    target = tmp_path / "default.txt"
    target.write_text("default report")
    cli = Command(
        "cli",
        add_help_option=False,
        context_settings={"default_map": {"out": str(target)}},
        params=[Option(["--out"], type=File("w", lazy=False))],
    )
    comp = ShellComplete(cli, {}, "cli", "_CLI_COMPLETE")

    comp.get_completions([], "")

    assert target.read_text() == "default report"


def test_writable_file_envvar_not_opened(tmp_path, monkeypatch):
    target = tmp_path / "env.txt"
    target.write_text("env report")
    monkeypatch.setenv("CLI_OUT", str(target))
    cli = Command(
        "cli",
        add_help_option=False,
        params=[Option(["--out"], type=File("w", lazy=False), envvar="CLI_OUT")],
    )

    _get_completions(cli, [], "")

    assert target.read_text() == "env report"


def test_dash_does_not_write_stdout(monkeypatch):

    buf = io.StringIO()
    monkeypatch.setattr("sys.stdout", buf)
    cli = _writable_cli("w")

    _get_completions(cli, ["--out", "-"], "a")

    assert buf.getvalue() == ""


def test_dash_binary_does_not_write_stdout(monkeypatch):

    buf = io.BytesIO()
    monkeypatch.setattr("sys.stdout", buf)
    cli = _writable_cli("wb")

    _get_completions(cli, ["--out", "-"], "a")

    assert buf.getvalue() == b""


def test_readonly_file_still_converted(tmp_path):
    target = tmp_path / "input.txt"
    target.write_text("input")
    seen = {}

    def cb(ctx, param, value):
        seen["name"] = value.name
        seen["mode"] = value.mode
        seen["read"] = value.read()
        return value

    cli = Command(
        "cli",
        params=[
            Argument(["inp"], type=File("r"), callback=cb),
        ],
    )

    _get_completions(cli, [str(target)], "")

    assert seen == {"name": str(target), "mode": "r", "read": "input"}


def test_placeholder_name_and_mode(tmp_path):
    target = tmp_path / "report.txt"
    seen = {}

    def cb(ctx, param, value):
        seen["name"] = value.name
        seen["mode"] = value.mode
        seen["type"] = type(value)
        seen["source"] = ctx.get_parameter_source(param.name)
        return value

    cli = Command(
        "cli",
        params=[
            Option(["--out"], type=File("ab"), callback=cb),
            Argument(["name"], type=Choice(["a"])),
        ],
    )

    _get_completions(cli, ["--out", str(target)], "a")

    assert seen["name"] == str(target)
    assert seen["mode"] == "ab"
    assert seen["type"] is _CompletionFile
    assert seen["source"] is ParameterSource.COMMANDLINE


def test_placeholder_dash_name_and_mode(monkeypatch):

    monkeypatch.setattr("sys.stdout", io.StringIO())
    seen = {}

    def cb(ctx, param, value):
        seen["name"] = value.name
        seen["mode"] = value.mode
        return value

    cli = Command("cli", params=[Option(["--out"], type=File("w"), callback=cb)])

    _get_completions(cli, ["--out", "-"], "")

    assert seen == {"name": "-", "mode": "w"}


def test_placeholder_in_ctx_params(tmp_path):
    target = tmp_path / "report.txt"
    seen = {}

    def complete(ctx, param, incomplete):
        value = ctx.params["out"]
        seen["name"] = value.name
        seen["mode"] = value.mode
        return [incomplete.upper()]

    cli = Command(
        "cli",
        params=[
            Option(["--out"], type=File("w")),
            Argument(["name"], shell_complete=complete),
        ],
    )

    words = _get_words(cli, ["--out", str(target)], "a")

    assert words == ["A"]
    assert seen == {"name": str(target), "mode": "w"}


def test_placeholder_simulated_io(tmp_path, monkeypatch):

    monkeypatch.setattr("sys.stdout", io.StringIO())
    target = tmp_path / "report.txt"
    target.write_text("existing")

    def cb(ctx, param, value):
        # IO requested through the value is simulated in memory.
        value.write("simulated")
        value.flush()
        value.seek(0)
        assert value.read() == "simulated"
        return value

    cli = Command(
        "cli",
        params=[
            Option(["--out"], type=File("w+"), callback=cb),
            Argument(["name"], type=Choice(["a"])),
        ],
    )

    _get_completions(cli, ["--out", str(target)], "a")

    assert target.read_text() == "existing"


def test_placeholder_binary_io(tmp_path):
    target = tmp_path / "report.bin"
    target.write_bytes(b"existing")

    def cb(ctx, param, value):
        n = value.write(b"simulated")
        assert n == len(b"simulated")
        return value

    cli = Command(
        "cli",
        params=[
            Option(["--out"], type=File("wb"), callback=cb),
            Argument(["name"], type=Choice(["a"])),
        ],
    )

    _get_completions(cli, ["--out", str(target)], "a")

    assert target.read_bytes() == b"existing"


def test_placeholder_write_only_read_raises(tmp_path):
    def cb(ctx, param, value):
        with pytest.raises(FileError):
            value.read()
        return value

    cli = Command("cli", params=[Option(["--out"], type=File("w"), callback=cb)])

    _get_completions(cli, ["--out", str(tmp_path / "x")], "")


def test_placeholder_fileno_raises(tmp_path):
    def cb(ctx, param, value):
        with pytest.raises(OSError):
            value.fileno()
        return value

    cli = Command("cli", params=[Option(["--out"], type=File("w"), callback=cb)])

    _get_completions(cli, ["--out", str(tmp_path / "x")], "")


def test_placeholder_close_delivers_nothing(tmp_path):
    target = tmp_path / "report.txt"
    target.write_text("existing")

    def cb(ctx, param, value):
        # Keeping the value and closing it after completion must not
        # deliver anything to the real target.
        value.write("late")
        value.close()
        return value

    cli = Command(
        "cli",
        params=[
            Option(["--out"], type=File("w", atomic=True), callback=cb),
            Argument(["name"], type=Choice(["a"])),
        ],
    )

    _get_completions(cli, ["--out", str(target)], "a")

    assert target.read_text() == "existing"
    assert list(tmp_path.iterdir()) == [target]


def test_callback_file_error_returns_empty(tmp_path):
    def cb(ctx, param, value):
        raise FileError(value.name, hint="refusing")

    cli = Command("cli", params=[Option(["--out"], type=File("w"), callback=cb)])

    assert _get_completions(cli, ["--out", str(tmp_path / "x")], "") == []
    assert list(tmp_path.iterdir()) == []


def test_shell_complete_file_error_returns_empty(tmp_path):
    def complete(ctx, param, incomplete):
        raise FileError(ctx.params["out"].name, hint="refusing")

    cli = Command(
        "cli",
        params=[
            Option(["--out"], type=File("w")),
            Argument(["name"], shell_complete=complete),
        ],
    )

    assert _get_completions(cli, ["--out", str(tmp_path / "x")], "a") == []


def test_nested_group_callback_file_error_returns_empty(tmp_path):
    target = tmp_path / "out.txt"
    target.write_text("x")
    readonly = tmp_path / "in.txt"
    readonly.write_text("data")

    def cb(ctx, param, value):
        raise FileError(value.name, hint="refusing")

    sub = Command(
        "sub",
        params=[
            Option(["--out"], type=File("w"), callback=cb),
            Option(["--in"], type=File("r")),
            Argument(["name"], type=Choice(["a"])),
        ],
    )
    group = Group("grp", commands=[sub])
    cli = Group("cli", commands=[group])

    assert (
        _get_completions(
            cli, ["grp", "sub", "--in", str(readonly), "--out", str(target)], "a"
        )
        == []
    )
    # Teardown leaves every file alone, including the real read-only file.
    assert target.read_text() == "x"
    assert readonly.read_text() == "data"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["in.txt", "out.txt"]


def test_chained_callback_file_error_returns_empty(tmp_path):
    target = tmp_path / "out.txt"
    target.write_text("x")

    def cb(ctx, param, value):
        raise FileError(value.name, hint="refusing")

    sub = Command(
        "sub",
        params=[
            Option(["--out"], type=File("w"), callback=cb),
            Argument(["name"], type=Choice(["a"])),
        ],
    )
    cli = Group("cli", chain=True, commands=[sub])

    assert _get_completions(cli, ["sub", "--out", str(target)], "a") == []
    assert target.read_text() == "x"
    assert [p.name for p in tmp_path.iterdir()] == ["out.txt"]


def test_writable_file_nested_group(tmp_path):
    target = tmp_path / "report.txt"
    target.write_text("existing")
    sub = Command(
        "sub",
        params=[
            Option(["--out"], type=File("w", lazy=False)),
            Argument(["name"], type=Choice(["a"])),
        ],
    )
    cli = Group("cli", commands=[sub])

    words = _get_words(cli, ["sub", "--out", str(target)], "a")

    assert words == ["a"]
    assert target.read_text() == "existing"


def test_writable_file_chained_group(tmp_path):
    target = tmp_path / "report.txt"
    target.write_text("existing")
    sub = Command(
        "sub",
        params=[
            Option(["--out"], type=File("w", lazy=False)),
            Argument(["name"], type=Choice(["a"])),
        ],
    )
    cli = Group("cli", chain=True, commands=[sub])

    words = _get_words(cli, ["sub", "--out", str(target)], "a")

    assert words == ["a"]
    assert target.read_text() == "existing"


def test_concurrent_real_main_still_writes(tmp_path):
    target = tmp_path / "report.txt"
    target.write_text("existing")
    thread_target = tmp_path / "thread.txt"
    errors = []

    def cb(ctx, param, value):
        # The completion value is the in-memory placeholder.
        assert isinstance(value, _CompletionFile)
        value.write("in memory only")

        def run_real():
            try:
                real = Command(
                    "real",
                    params=[Option(["--out"], type=File("w", lazy=False))],
                    callback=lambda out: out.write("real"),
                )
                real.main(["--out", str(thread_target)], standalone_mode=False)
            except Exception as e:  # pragma: no cover - surfaced below
                errors.append(e)

        thread = threading.Thread(target=run_real)
        thread.start()
        thread.join()
        return value

    cli = Command(
        "cli",
        params=[
            Option(["--out"], type=File("w"), callback=cb),
            Argument(["name"], type=Choice(["a"])),
        ],
    )

    words = _get_words(cli, ["--out", str(target)], "a")

    assert words == ["a"]
    assert errors == []
    assert target.read_text() == "existing"
    assert thread_target.read_text() == "real"


def test_nested_main_inside_completion_writes(tmp_path):
    completion_target = tmp_path / "completion.txt"
    nested_target = tmp_path / "nested.txt"
    nested = Command(
        "nested",
        params=[Option(["--out"], type=File("w", lazy=False))],
        callback=lambda out: out.write("nested real write"),
    )

    def cb(ctx, param, value):
        # A Command.main started by the completion callback follows the
        # normal rules and may write real files.
        nested.main(["--out", str(nested_target)], standalone_mode=False)
        return value

    cli = Command(
        "cli",
        params=[
            Option(["--out"], type=File("w"), callback=cb),
            Argument(["name"], type=Choice(["a"])),
        ],
    )

    words = _get_words(cli, ["--out", str(completion_target)], "a")

    assert words == ["a"]
    assert not completion_target.exists()
    assert nested_target.read_text() == "nested real write"


def test_real_main_not_marked_as_completion(tmp_path):
    target = tmp_path / "real.txt"
    seen = {}

    def cb(ctx, param, value):
        seen["shell_completion"] = ctx.shell_completion
        seen["file_like"] = hasattr(value, "fileno")
        return value

    cli = Command("cli", params=[Option(["--out"], type=File("w"), callback=cb)])

    cli.main(["--out", str(target)], standalone_mode=False)

    assert seen["shell_completion"] is False
    assert seen["file_like"] is True
    assert target.exists()


def test_custom_callback_opened_file_out_of_scope(tmp_path):
    # Files opened by the callback itself with plain open() are not
    # managed by click.File and are outside the completion protection.
    scratch = tmp_path / "scratch.txt"

    def cb(ctx, param, value):
        assert isinstance(value, _CompletionFile)
        with open(scratch, "w") as f:
            f.write("callback managed this itself")
        return value

    cli = Command("cli", params=[Option(["--out"], type=File("w"), callback=cb)])

    _get_completions(cli, ["--out", str(tmp_path / "x")], "")

    assert scratch.read_text() == "callback managed this itself"


def test_completion_context_flag_inherits(tmp_path):
    seen = {}

    def complete(ctx, param, incomplete):
        node = ctx
        flags = []
        while node is not None:
            flags.append(node.shell_completion)
            node = node.parent
        seen["flags"] = flags
        return []

    sub = Command("sub", params=[Argument(["name"], shell_complete=complete)])
    group = Group("grp", commands=[sub])
    cli = Group("cli", commands=[group])

    _get_completions(cli, ["grp", "sub"], "a")

    assert seen["flags"] and all(seen["flags"])
