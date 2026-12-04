"""Tests for ``@path`` argument file expansion and ``direct_only`` options.

The feature is enabled with the ``argfile_root`` context setting. Files
contain a UTF-8 JSON array of strings. Options marked ``direct_only``
must always be provided directly instead of through a file.
"""

from __future__ import annotations

import json
import os

import pytest

import click
from click._argfile import ArgfileExpander
from click._argfile import MAX_ARG_FILES
from click._argfile import MAX_ARG_STRINGS
from click._argfile import Token
from click.shell_completion import ShellComplete
from click.testing import CliRunner


@pytest.fixture()
def root(tmp_path):
    """A directory usable as ``argfile_root`` with a couple of files."""
    (tmp_path / "opts.json").write_text(json.dumps(["--name", "alice", "pos"]))
    (tmp_path / "nested.json").write_text(json.dumps(["@opts.json"]))
    return tmp_path


@pytest.fixture()
def completion_cli(root):
    cli = click.Command(
        "cli",
        context_settings={"argfile_root": str(root)},
        params=[
            click.Option(["--verbose"], is_flag=True),
            click.Option(["--scope"], direct_only=True),
        ],
    )
    return cli


def _write(root, name, data):
    (root / name).write_text(json.dumps(data))


def _get_words(cli, args, incomplete, **ctx_args):
    comp = ShellComplete(cli, ctx_args, cli.name, "_CLICK_COMPLETE")
    return [item.value for item in comp.get_completions(args, incomplete)]


def test_expand_basic(runner, root):
    @click.command()
    @click.option("--name")
    @click.argument("rest", nargs=-1)
    def cli(name, rest):
        click.echo(f"{name}|{'|'.join(rest)}")

    cli.context_settings = {"argfile_root": str(root)}

    result = runner.invoke(cli, ["@opts.json"])
    assert result.exit_code == 0
    assert result.output == "alice|pos\n"


def test_expand_nested(runner, root):
    @click.command()
    @click.option("--name")
    @click.argument("rest", nargs=-1)
    def cli(name, rest):
        click.echo(name)

    cli.context_settings = {"argfile_root": str(root)}

    result = runner.invoke(cli, ["@nested.json"])
    assert result.exit_code == 0
    assert result.output == "alice\n"


def test_inner_path_relative_to_file(runner, root):
    sub = root / "sub"
    sub.mkdir()
    (sub / "inner.json").write_text(json.dumps(["--name", "bob"]))
    (sub / "up.json").write_text(json.dumps(["@../opts.json"]))

    @click.command()
    @click.option("--name")
    @click.argument("rest", nargs=-1)
    def cli(name, rest):
        click.echo(name)

    cli.context_settings = {"argfile_root": str(root)}

    result = runner.invoke(cli, ["@sub/inner.json"])
    assert result.exit_code == 0
    assert result.output == "bob\n"

    result = runner.invoke(cli, ["@sub/up.json"])
    assert result.exit_code == 0
    assert result.output == "alice\n"


def test_escaped_reference(runner, root):
    @click.command()
    @click.argument("rest", nargs=-1)
    def cli(rest):
        click.echo("|".join(rest))

    cli.context_settings = {"argfile_root": str(root)}

    result = runner.invoke(cli, ["@@opts.json"])
    assert result.exit_code == 0
    assert result.output == "@opts.json\n"

    # Only the first "@" is removed for "@@@".
    result = runner.invoke(cli, ["@@@opts.json"])
    assert result.exit_code == 0
    assert result.output == "@@opts.json\n"


def test_escaped_reference_in_file_keeps_origin(runner, root):
    (root / "esc.json").write_text(json.dumps(["@@literal"]))

    expanded = ArgfileExpander(str(root)).expand(["@esc.json"])
    assert len(expanded) == 1
    assert str(expanded[0]) == "@literal"
    assert expanded[0].direct is False


def test_expand_after_double_dash(runner, root):
    @click.command()
    @click.option("--name")
    @click.argument("rest", nargs=-1)
    def cli(name, rest):
        click.echo(f"{name}|{'|'.join(rest)}")

    cli.context_settings = {"argfile_root": str(root)}

    result = runner.invoke(cli, ["--", "@opts.json"])
    assert result.exit_code == 0
    # Everything after "--" is positional, but files still expand.
    assert result.output == "None|--name|alice|pos\n"


def test_disabled_without_root(runner):
    seen = []

    @click.command()
    @click.option("--scope", direct_only=True)
    @click.argument("rest", nargs=-1)
    def cli(scope, rest):
        seen.append(scope)
        click.echo("|".join(rest))

    result = runner.invoke(cli, ["@opts.json", "--scope", "x"])
    assert result.exit_code == 0
    assert result.output == "@opts.json\n"
    assert seen == ["x"]


def test_empty_path_rejected(runner, root):
    @click.command()
    def cli():
        click.echo("ran")

    cli.context_settings = {"argfile_root": str(root)}
    result = runner.invoke(cli, ["@"])
    assert result.exit_code == 2
    assert "Empty argument file path" in result.output
    assert "ran" not in result.output


@pytest.mark.parametrize("reference", ["@/etc/passwd"])
def test_absolute_path_rejected(runner, root, reference):
    @click.command()
    def cli():
        click.echo("ran")

    cli.context_settings = {"argfile_root": str(root)}
    result = runner.invoke(cli, [reference])
    assert result.exit_code == 2
    assert "must be relative" in result.output


@pytest.mark.skipif(os.name == "nt", reason="POSIX relative path semantics")
def test_drive_colon_is_relative_on_posix(runner, root):
    # On POSIX a colon is a valid filename character, so "C:/windows" is a
    # relative path that simply does not exist, not an absolute path.
    @click.command()
    def cli():
        click.echo("ran")

    cli.context_settings = {"argfile_root": str(root)}
    result = runner.invoke(cli, ["@C:/windows"])
    assert result.exit_code == 2
    assert "Could not read argument file" in result.output


@pytest.mark.parametrize("reference", ["@../outside", "@a/../../outside", "@./../x"])
def test_path_outside_root_rejected(runner, root, reference):
    @click.command()
    def cli():
        click.echo("ran")

    cli.context_settings = {"argfile_root": str(root)}
    result = runner.invoke(cli, [reference])
    assert result.exit_code == 2
    assert "outside the root" in result.output


def test_symlink_outside_root_rejected(runner, tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    target = tmp_path / "outside.json"
    target.write_text(json.dumps(["x"]))
    (root / "link.json").symlink_to(target)

    @click.command()
    @click.argument("rest", nargs=-1)
    def cli(rest):
        click.echo("ran")

    cli.context_settings = {"argfile_root": str(root)}
    result = runner.invoke(cli, ["@link.json"])
    assert result.exit_code == 2
    assert "outside the root" in result.output


def test_missing_file_rejected(runner, root):
    @click.command()
    def cli():
        click.echo("ran")

    cli.context_settings = {"argfile_root": str(root)}
    result = runner.invoke(cli, ["@missing.json"])
    assert result.exit_code == 2
    assert "Could not read argument file" in result.output
    assert "ran" not in result.output


def test_unreadable_file_rejected(runner, root):
    _write(root, "noperm.json", ["x"])
    (root / "noperm.json").chmod(0)

    @click.command()
    def cli():
        click.echo("ran")

    cli.context_settings = {"argfile_root": str(root)}

    if os.geteuid() == 0:
        pytest.skip("root bypasses file permissions")

    result = runner.invoke(cli, ["@noperm.json"])
    assert result.exit_code == 2
    assert "Could not read argument file" in result.output


def test_malformed_json_rejected(runner, root):
    (root / "bad.json").write_text("{not json")

    @click.command()
    def cli():
        click.echo("ran")

    cli.context_settings = {"argfile_root": str(root)}
    result = runner.invoke(cli, ["@bad.json"])
    assert result.exit_code == 2
    assert "valid JSON" in result.output


def test_non_utf8_rejected(runner, root):
    (root / "bin.json").write_bytes(b'["\xff\xfe"]')

    @click.command()
    def cli():
        click.echo("ran")

    cli.context_settings = {"argfile_root": str(root)}
    result = runner.invoke(cli, ["@bin.json"])
    assert result.exit_code == 2
    assert "valid JSON" in result.output


def test_non_string_array_rejected(runner, root):
    (root / "mixed.json").write_text(json.dumps(["ok", 5]))

    @click.command()
    def cli():
        click.echo("ran")

    cli.context_settings = {"argfile_root": str(root)}
    result = runner.invoke(cli, ["@mixed.json"])
    assert result.exit_code == 2
    assert "JSON array of strings" in result.output


def test_object_instead_of_array_rejected(runner, root):
    (root / "obj.json").write_text(json.dumps({"a": 1}))

    @click.command()
    def cli():
        click.echo("ran")

    cli.context_settings = {"argfile_root": str(root)}
    result = runner.invoke(cli, ["@obj.json"])
    assert result.exit_code == 2


def test_circular_reference_rejected(runner, root):
    (root / "c1.json").write_text(json.dumps(["@c2.json"]))
    (root / "c2.json").write_text(json.dumps(["@c1.json"]))

    @click.command()
    def cli():
        click.echo("ran")

    cli.context_settings = {"argfile_root": str(root)}
    result = runner.invoke(cli, ["@c1.json"])
    assert result.exit_code == 2
    assert "Circular reference" in result.output


def test_self_reference_rejected(runner, root):
    (root / "self.json").write_text(json.dumps(["@self.json"]))

    cli = click.Command("cli", context_settings={"argfile_root": str(root)})
    result = CliRunner().invoke(cli, ["@self.json"])
    assert result.exit_code == 2
    assert "Circular reference" in result.output


def test_file_limit(runner, root):
    for index in range(MAX_ARG_FILES):
        _write(root, f"f{index}.json", ["x"])

    # One referencing file plus 31 referenced files is 32 distinct paths.
    (root / "ok.json").write_text(
        json.dumps([f"@f{i}.json" for i in range(MAX_ARG_FILES - 1)])
    )
    (root / "too_many.json").write_text(
        json.dumps([f"@f{i}.json" for i in range(MAX_ARG_FILES)])
    )

    @click.command()
    @click.argument("rest", nargs=-1)
    def cli(rest):
        click.echo(str(len(rest)))

    cli.context_settings = {"argfile_root": str(root)}

    result = runner.invoke(cli, ["@ok.json"])
    assert result.exit_code == 0
    assert result.output == f"{MAX_ARG_FILES - 1}\n"

    result = runner.invoke(cli, ["@too_many.json"])
    assert result.exit_code == 2
    assert "limit exceeded" in result.output


def test_repeated_reference_reads_once(runner, root):
    (root / "dup.json").write_text(
        json.dumps(["@opts.json", "@opts.json", "@./opts.json"])
    )

    @click.command()
    @click.option("--name")
    @click.argument("rest", nargs=-1)
    def cli(name, rest):
        click.echo(f"{name}|{'|'.join(rest)}")

    cli.context_settings = {"argfile_root": str(root)}

    result = runner.invoke(cli, ["@dup.json"])
    assert result.exit_code == 0
    assert result.output == "alice|pos|pos|pos\n"

    expander = ArgfileExpander(str(root))
    expander.expand(["@dup.json"])
    assert expander.path_count == 2


def test_string_limit_keeps_invocation_usable(runner, root):
    (root / "big.json").write_text(json.dumps(["v"] * (MAX_ARG_STRINGS + 10)))
    (root / "more.json").write_text(json.dumps(["--name", "alice"]))

    @click.command()
    @click.option("--name")
    @click.argument("rest", nargs=-1)
    def cli(name, rest):
        click.echo(f"{name}|{len(rest)}")

    cli.context_settings = {"argfile_root": str(root)}

    result = runner.invoke(cli, ["@big.json", "@more.json"])
    # The cap is reached, so "@more.json" stays a literal argument instead
    # of being expanded, and the command still runs.
    assert result.exit_code == 0
    assert result.output == f"None|{MAX_ARG_STRINGS + 11}\n"


def test_string_limit_exact_boundary(root):
    (root / "exact.json").write_text(json.dumps(["v"] * (MAX_ARG_STRINGS - 1)))
    expander = ArgfileExpander(str(root))
    out = expander.expand(["@exact.json", "@opts.json"])
    # The reference plus its 4095 strings reach the cap, so the next
    # reference is kept literally.
    assert out[-1] == "@opts.json"
    assert expander.string_count == MAX_ARG_STRINGS


def test_expansion_does_not_mutate_input(root):
    expander = ArgfileExpander(str(root))
    args = ["@opts.json", "tail"]
    original = list(args)
    expander.expand(args)
    assert args == original


def test_direct_only_option_direct_value(runner, root):
    @click.command()
    @click.option("--scope", direct_only=True)
    def cli(scope):
        click.echo(scope)

    cli.context_settings = {"argfile_root": str(root)}

    result = runner.invoke(cli, ["--scope", "secret"])
    assert result.exit_code == 0
    assert result.output == "secret\n"


def test_direct_only_option_from_file_rejected(runner, root):
    _write(root, "scope.json", ["--scope", "secret"])

    @click.command()
    @click.option("--scope", direct_only=True)
    def cli(scope):
        click.echo("callback ran")

    cli.context_settings = {"argfile_root": str(root)}

    result = runner.invoke(cli, ["@scope.json"])
    assert result.exit_code == 2
    assert "must be provided directly" in result.output
    assert "callback ran" not in result.output


def test_direct_only_inline_value_rejected(runner, root):
    _write(root, "inline.json", ["--scope=secret"])

    @click.command()
    @click.option("--scope", direct_only=True)
    def cli(scope):
        click.echo(scope)

    cli.context_settings = {"argfile_root": str(root)}
    assert runner.invoke(cli, ["@inline.json"]).exit_code == 2

    _write(root, "short.json", ["-ssecret"])
    _write(root, "short2.json", ["-s", "secret"])

    @click.command()
    @click.option("-s", "--scope", direct_only=True)
    def cli2(scope):
        click.echo(scope)

    cli2.context_settings = {"argfile_root": str(root)}
    assert runner.invoke(cli2, ["@short.json"]).exit_code == 2
    assert runner.invoke(cli2, ["@short2.json"]).exit_code == 2
    assert runner.invoke(cli2, ["-ssecret"]).exit_code == 0


def test_direct_only_flag_rejected(runner, root):
    _write(root, "flag.json", ["--on"])

    @click.command()
    @click.option("--on/--off", direct_only=True)
    def cli(on):
        click.echo(str(on))

    cli.context_settings = {"argfile_root": str(root)}
    assert runner.invoke(cli, ["@flag.json"]).exit_code == 2
    result = runner.invoke(cli, ["--on"])
    assert result.exit_code == 0
    assert result.output == "True\n"


def test_direct_only_nargs_value_rejected(runner, root):
    _write(root, "pair.json", ["--pair", "a", "b"])

    @click.command()
    @click.option("--pair", nargs=2, direct_only=True)
    def cli(pair):
        click.echo(str(pair))

    cli.context_settings = {"argfile_root": str(root)}
    assert runner.invoke(cli, ["@pair.json"]).exit_code == 2

    result = runner.invoke(cli, ["--pair", "a", "b"])
    assert result.exit_code == 0


def test_direct_only_multiple_and_count(runner, root):
    _write(root, "multi.json", ["--m", "a", "--m", "b"])
    _write(root, "count.json", ["-v", "-v"])

    @click.command()
    @click.option("--m", multiple=True, direct_only=True)
    def multi(m):
        click.echo("|".join(m))

    multi.context_settings = {"argfile_root": str(root)}
    assert runner.invoke(multi, ["@multi.json"]).exit_code == 2
    assert runner.invoke(multi, ["--m", "a", "--m", "b"]).exit_code == 0

    @click.command()
    @click.option("-v", count=True, direct_only=True)
    def counted(v):
        click.echo(str(v))

    counted.context_settings = {"argfile_root": str(root)}
    assert runner.invoke(counted, ["@count.json"]).exit_code == 2
    result = runner.invoke(counted, ["-vv"])
    assert result.exit_code == 0
    assert result.output == "2\n"


def test_direct_only_prompt_when_absent(runner, root):
    @click.command()
    @click.option("--scope", direct_only=True, prompt=True)
    def cli(scope):
        click.echo(scope)

    cli.context_settings = {"argfile_root": str(root)}

    result = runner.invoke(cli, [], input="typed\n")
    assert result.exit_code == 0
    assert "typed" in result.output

    _write(root, "prompt.json", ["--scope", "secret"])
    result = runner.invoke(cli, ["@prompt.json"], input="typed\n")
    assert result.exit_code == 2


def test_direct_only_empty_file_uses_default(runner, root):
    (root / "empty.json").write_text("[]")

    @click.command()
    @click.option("--scope", direct_only=True, default="default")
    def cli(scope):
        click.echo(scope)

    cli.context_settings = {"argfile_root": str(root)}
    result = runner.invoke(cli, ["@empty.json"])
    assert result.exit_code == 0
    assert result.output == "default\n"


def test_direct_only_indirect_then_direct_still_rejected(runner, root):
    _write(root, "scope.json", ["--scope", "from-file"])

    @click.command()
    @click.option("--scope", direct_only=True)
    def cli(scope):
        click.echo(scope)

    cli.context_settings = {"argfile_root": str(root)}

    # Even though the later occurrence is direct and overrides the value,
    # the earlier indirect occurrence is still a violation.
    result = runner.invoke(cli, ["@scope.json", "--scope", "direct"])
    assert result.exit_code == 2


def test_direct_only_other_sources_allowed(runner, root, monkeypatch):
    @click.command()
    @click.option("--scope", direct_only=True, default="default")
    def cli(scope):
        click.echo(scope)

    cli.context_settings = {"argfile_root": str(root)}

    result = runner.invoke(cli, [])
    assert result.exit_code == 0
    assert result.output == "default\n"

    @click.command()
    @click.option("--scope", direct_only=True, envvar="SCOPE")
    def cli_env(scope):
        click.echo(scope)

    cli_env.context_settings = {"argfile_root": str(root)}
    result = runner.invoke(cli_env, [], env={"SCOPE": "from-env"})
    assert result.exit_code == 0
    assert result.output == "from-env\n"


def test_direct_only_default_map(runner, root):
    @click.command()
    @click.option("--scope", direct_only=True)
    def cli(scope):
        click.echo(scope)

    cli.context_settings = {
        "argfile_root": str(root),
        "default_map": {"scope": "mapped"},
    }
    result = runner.invoke(cli, [])
    assert result.exit_code == 0
    assert result.output == "mapped\n"


def test_direct_only_does_not_run_callbacks(runner, root):
    calls = []

    def callback(ctx, param, value):
        calls.append(value)
        return value

    @click.command()
    @click.option("--scope", direct_only=True, callback=callback)
    def cli(scope):
        calls.append("command")

    cli.context_settings = {"argfile_root": str(root)}
    _write(root, "scope.json", ["--scope", "secret"])

    result = runner.invoke(cli, ["@scope.json"])
    assert result.exit_code == 2
    assert calls == []


def test_option_callback_runs_once_on_valid_expansion(runner, root):
    calls = []
    (root / "name.json").write_text(json.dumps(["--name", "alice"]))

    def callback(ctx, param, value):
        calls.append(value)
        return value

    @click.command()
    @click.option("--name", callback=callback)
    def cli(name):
        click.echo(name)

    cli.context_settings = {"argfile_root": str(root)}
    result = runner.invoke(cli, ["@name.json"])
    assert result.exit_code == 0
    assert calls == ["alice"]


def test_nested_group_parent_obj_visible_to_child(runner, root):
    seen = []

    @click.group()
    @click.option("--scope", direct_only=True)
    @click.pass_context
    def group(ctx, scope):
        ctx.obj = {"scope": scope}

    @group.command()
    @click.option(
        "--name",
        callback=lambda ctx, param, value: seen.append(ctx.obj) or value,
    )
    @click.argument("rest", nargs=-1)
    def sub(name, rest):
        click.echo(f"{click.get_current_context().obj['scope']}|{name}")

    group.context_settings = {"argfile_root": str(root)}

    result = runner.invoke(group, ["--scope", "s", "sub", "@opts.json"])
    assert result.exit_code == 0
    assert result.output == "s|alice\n"
    assert seen == [{"scope": "s"}]

    # A violation on the group option prevents every command callback.
    _write(root, "scope.json", ["--scope", "secret"])
    result = runner.invoke(group, ["@scope.json", "sub"])
    assert result.exit_code == 2


def test_chained_group_checks_direct_only(runner, root):
    ran = []

    @click.group(chain=True)
    @click.option("--scope", direct_only=True)
    def group(scope):
        pass

    @group.command()
    def one():
        ran.append("one")

    group.context_settings = {"argfile_root": str(root)}
    _write(root, "scope.json", ["--scope", "secret"])

    result = runner.invoke(group, ["@scope.json", "one"])
    assert result.exit_code == 2
    assert ran == []

    result = runner.invoke(group, ["--scope", "s", "one"])
    assert result.exit_code == 0
    assert ran == ["one"]


def test_main_standalone_mode_raises_usage_error(root):
    @click.command()
    @click.option("--scope", direct_only=True)
    def cli(scope):
        pass

    cli.context_settings = {"argfile_root": str(root)}
    _write(root, "scope.json", ["--scope", "secret"])

    with pytest.raises(click.UsageError):
        cli.main(["@scope.json"], standalone_mode=False)


def test_context_inherits_argfile_root(root):
    cli = click.Command("cli", context_settings={"argfile_root": str(root)})
    ctx = cli.make_context("cli", [])
    assert ctx.argfile_root == str(root)

    sub_cmd = click.Command("sub")
    sub_ctx = sub_cmd.make_context("sub", [], parent=ctx)
    assert sub_ctx.argfile_root == str(root)


def test_expander_shared_across_contexts(root):
    cli = click.Command("cli", context_settings={"argfile_root": str(root)})
    ctx = cli.make_context("cli", [])
    sub_cmd = click.Command("sub")
    sub_ctx = sub_cmd.make_context("sub", [], parent=ctx)

    from click._argfile import get_expander

    assert get_expander(ctx) is get_expander(sub_ctx)


def test_completion_normal(completion_cli):
    words = _get_words(completion_cli, [], "-")
    assert words == ["--verbose", "--scope", "--help"]


def test_completion_expands_files(completion_cli, root):
    (root / "good.json").write_text(json.dumps(["--verbose", "x"]))
    words = _get_words(completion_cli, ["@good.json"], "-")
    assert "--scope" in words
    assert "--verbose" not in words


def test_completion_bad_file_no_suggestions(completion_cli, root):
    (root / "bad.json").write_text("{broken")
    words = _get_words(completion_cli, ["@bad.json"], "-")
    assert words == []


def test_completion_direct_only_violation_no_suggestions(completion_cli, root):
    (root / "scope.json").write_text(json.dumps(["--scope", "secret"]))
    words = _get_words(completion_cli, ["@scope.json"], "-")
    assert words == []


def test_completion_incomplete_fragment_not_opened(completion_cli, root):
    # The incomplete value only participates in completion; even though it
    # looks like a file reference, it must never be read.
    words = _get_words(completion_cli, [], "@does-not-exist")
    assert isinstance(words, list)
    assert not (root / "does-not-exist").exists()


def test_completion_without_root_unchanged():
    cli = click.Command("cli", params=[click.Option(["--verbose"])])
    words = _get_words(cli, [], "-")
    assert words == ["--verbose", "--help"]


def test_completion_missing_file_complete_arg_no_suggestions(completion_cli):
    # A complete "@path" argument that cannot be read suppresses results;
    # only the incomplete fragment is allowed to point at a missing file.
    words = _get_words(completion_cli, ["@missing.json"], "")
    assert words == []


def test_completion_group_expands_file(root):
    sub = click.Command(
        "sub",
        params=[click.Argument(["pick"], type=click.Choice(["a1", "a2"]))],
    )
    group = click.Group(
        "group",
        context_settings={"argfile_root": str(root)},
        commands=[sub],
    )
    (root / "cmd.json").write_text(json.dumps(["sub"]))
    # Expanding the file enters the "sub" command, whose argument offers
    # the choice completions.
    words = _get_words(group, ["@cmd.json"], "a")
    assert words == ["a1", "a2"]


def test_token_is_string():
    token = Token("x", direct=False)
    assert token == "x"
    assert isinstance(token, str)
    assert token.direct is False
    assert Token("y").direct is True
    # Slicing produces a plain str, not a Token.
    assert type(token[:1]) is str


def test_string_count_includes_originals_and_expanded(root):
    expander = ArgfileExpander(str(root))
    expander.expand(["p", "@opts.json", "q"])
    # 3 original tokens plus the 3 strings from opts.json.
    assert expander.string_count == 6


def test_group_subcommand_expansion(runner, root):
    (root / "args.json").write_text(json.dumps(["a", "b"]))

    @click.group()
    def group():
        pass

    @group.command()
    @click.argument("rest", nargs=-1)
    def sub(rest):
        click.echo("|".join(rest))

    group.context_settings = {"argfile_root": str(root)}
    result = runner.invoke(group, ["sub", "@args.json"])
    assert result.exit_code == 0
    assert result.output == "a|b\n"


def test_context_settings_on_group(root):
    group = click.Group(
        "group",
        context_settings={"argfile_root": str(root)},
        commands=[click.Command("sub")],
        no_args_is_help=False,
    )
    ctx = group.make_context("group", [])
    assert ctx.argfile_root == str(root)
