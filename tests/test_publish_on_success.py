from __future__ import annotations

import io
import threading

import pytest

import click
from click import BadParameter
from click import FileError


def _publish_file(mode: str = "wb") -> click.File:
    return click.File(mode, atomic=True, publish_on_success=True)


def test_publish_on_success_defaults_to_disabled():
    assert click.File("wb", atomic=True).publish_on_success is False
    assert click.File("w").publish_on_success is False


@pytest.mark.parametrize("mode", ["r", "rb", "rt", "a", "ab", "r+", "w+", "x"])
def test_publish_on_success_only_accepts_write_modes(mode):
    with pytest.raises(ValueError, match="publish_on_success"):
        click.File(mode, atomic=True, publish_on_success=True)


@pytest.mark.parametrize("mode", ["w", "wb"])
def test_publish_on_success_requires_atomic(mode):
    with pytest.raises(ValueError, match="atomic=True"):
        click.File(mode, publish_on_success=True)


@pytest.mark.parametrize("mode", ["w", "wb"])
def test_publish_on_success_constructs(mode):
    file_type = click.File(mode, atomic=True, publish_on_success=True)
    assert file_type.publish_on_success is True
    assert file_type.atomic is True
    assert file_type.mode == mode


def test_publish_delivers_complete_file_after_success(runner, tmp_path):
    target = tmp_path / "report.bin"
    target.write_bytes(b"OLD REPORT\n")

    @click.command()
    @click.argument("output", type=_publish_file("wb"))
    def audit(output):
        output.write(b"NEW REPORT\n")

    result = runner.invoke(audit, [str(target)], catch_exceptions=False)

    assert result.exit_code == 0
    assert result.exception is None
    assert target.read_bytes() == b"NEW REPORT\n"
    assert not list(tmp_path.glob(".__atomic-write*"))


def test_publish_text_mode_with_encoding(runner, tmp_path):
    target = tmp_path / "report.txt"

    @click.command()
    @click.argument(
        "output",
        type=click.File("w", encoding="utf-8", atomic=True, publish_on_success=True),
    )
    def audit(output):
        output.write("hëllo report\n")

    result = runner.invoke(audit, [str(target)], catch_exceptions=False)

    assert result.exit_code == 0
    assert target.read_text(encoding="utf-8") == "hëllo report\n"


def test_publish_option_delivers(runner, tmp_path):
    target = tmp_path / "report.txt"

    @click.command()
    @click.option("--output", type=_publish_file())
    def audit(output):
        output.write(b"option report\n")

    result = runner.invoke(audit, ["--output", str(target)], catch_exceptions=False)

    assert result.exit_code == 0
    assert target.read_bytes() == b"option report\n"


def test_publish_lazy_file_never_opened_delivers_nothing(runner, tmp_path):
    target = tmp_path / "report.txt"

    @click.command()
    @click.argument("output", type=_publish_file("w"))
    def audit(output):
        # The default write mode is lazy; the callback never touches it.
        assert "unopened file" in repr(output)

    result = runner.invoke(audit, [str(target)], catch_exceptions=False)

    assert result.exit_code == 0
    assert result.exception is None
    assert not target.exists()
    assert not list(tmp_path.glob(".__atomic-write*"))


def test_publish_callback_exception_discards_output(runner, tmp_path):
    target = tmp_path / "report.txt"
    target.write_bytes(b"OLD REPORT\n")

    @click.command()
    @click.argument("output", type=_publish_file())
    def audit(output):
        output.write(b"NEW REPORT\n")
        raise RuntimeError("audit boom")

    result = runner.invoke(audit, [str(target)])

    assert result.exit_code == 1
    assert isinstance(result.exception, RuntimeError)
    assert target.read_bytes() == b"OLD REPORT\n"
    assert not list(tmp_path.glob(".__atomic-write*"))


def test_publish_exception_propagates_in_standalone_false(tmp_path):
    target = tmp_path / "report.txt"
    target.write_bytes(b"OLD REPORT\n")

    @click.command()
    @click.argument("output", type=_publish_file())
    def audit(output):
        output.write(b"NEW REPORT\n")
        raise ValueError("audit boom")

    with pytest.raises(ValueError, match="audit boom"):
        audit.main([str(target)], standalone_mode=False)

    assert target.read_bytes() == b"OLD REPORT\n"
    assert not list(tmp_path.glob(".__atomic-write*"))


@pytest.mark.parametrize("code", [0, 1])
def test_publish_early_ctx_exit_discards(runner, tmp_path, code):
    target = tmp_path / "report.txt"
    target.write_bytes(b"OLD REPORT\n")

    @click.command()
    @click.argument("output", type=_publish_file())
    @click.pass_context
    def audit(ctx, output):
        output.write(b"NEW REPORT\n")
        ctx.exit(code)

    result = runner.invoke(audit, [str(target)])

    assert result.exit_code == code
    assert target.read_bytes() == b"OLD REPORT\n"
    assert not list(tmp_path.glob(".__atomic-write*"))


@pytest.mark.parametrize("code", [0, 1])
def test_publish_early_ctx_exit_standalone_false_returns_code(tmp_path, code):
    target = tmp_path / "report.txt"
    target.write_bytes(b"OLD REPORT\n")

    @click.command()
    @click.argument("output", type=_publish_file())
    @click.pass_context
    def audit(ctx, output):
        output.write(b"NEW REPORT\n")
        ctx.exit(code)

    return_code = audit.main([str(target)], standalone_mode=False)

    assert return_code == code
    assert target.read_bytes() == b"OLD REPORT\n"
    assert not list(tmp_path.glob(".__atomic-write*"))


def test_publish_target_is_directory_raises_file_error(runner, tmp_path):
    directory = tmp_path / "reports-dir"
    directory.mkdir()

    @click.command()
    @click.argument("output", type=_publish_file())
    def audit(output):
        output.write(b"NEW REPORT\n")

    result = runner.invoke(audit, [str(directory)], standalone_mode=False)

    assert isinstance(result.exception, FileError)
    assert directory.is_dir()
    assert not list(tmp_path.glob(".__atomic-write*"))

    standalone = runner.invoke(audit, [str(directory)])
    assert standalone.exit_code == 1
    assert "Could not open file" in standalone.output
    assert directory.is_dir()
    assert not list(tmp_path.glob(".__atomic-write*"))


def test_publish_flush_and_manual_close_do_not_deliver_early(runner, tmp_path):
    target = tmp_path / "order.txt"
    target.write_bytes(b"OLD\n")
    observed = []

    @click.group(invoke_without_command=True)
    @click.argument("output", type=_publish_file())
    @click.pass_context
    def cli(ctx, output):
        output.write(b"NEW\n")
        output.flush()
        output.close()
        observed.append(("callback", target.read_bytes()))
        ctx.call_on_close(lambda: observed.append(("cleanup", target.read_bytes())))

    @cli.result_callback()
    def report_result(result, output):
        observed.append(("result_callback", target.read_bytes()))

    result = runner.invoke(cli, [str(target)], catch_exceptions=False)

    assert result.exit_code == 0
    assert result.exception is None
    # The old report is still the on-disk target through the callback,
    # the result callback and resource cleanup.
    assert observed == [
        ("callback", b"OLD\n"),
        ("result_callback", b"OLD\n"),
        ("cleanup", b"OLD\n"),
    ]
    # Delivery happens once, after every phase succeeded.
    assert target.read_bytes() == b"NEW\n"


def test_publish_two_options_in_one_call_rejected(runner, tmp_path):
    first = tmp_path / "a.txt"
    second = tmp_path / "b.txt"
    file_type = _publish_file()

    @click.command()
    @click.option("--out-a", type=file_type)
    @click.option("--out-b", type=file_type)
    def cli(out_a, out_b):
        pass

    result = runner.invoke(
        cli,
        ["--out-a", str(first), "--out-b", str(second)],
        standalone_mode=False,
    )

    assert isinstance(result.exception, BadParameter)
    assert "only one" in result.exception.message.lower()
    assert not first.exists()
    assert not second.exists()
    assert not list(tmp_path.glob(".__atomic-write*"))


def test_publish_option_and_argument_in_one_call_rejected(runner, tmp_path):
    option_path = tmp_path / "opt.txt"
    argument_path = tmp_path / "arg.txt"
    file_type = _publish_file()

    @click.command()
    @click.option("--out", type=file_type)
    @click.argument("positional", type=file_type)
    def cli(out, positional):
        pass

    result = runner.invoke(
        cli,
        ["--out", str(option_path), str(argument_path)],
        standalone_mode=False,
    )

    assert isinstance(result.exception, BadParameter)
    assert not option_path.exists()
    assert not argument_path.exists()


def test_publish_group_option_and_subcommand_argument_rejected(runner, tmp_path):
    group_target = tmp_path / "group.txt"
    sub_target = tmp_path / "sub.txt"

    @click.group()
    @click.option("--group-out", type=_publish_file())
    @click.pass_context
    def group(ctx, group_out):
        pass

    @group.command()
    @click.argument("sub_out", type=_publish_file())
    def subcommand(sub_out):
        sub_out.write(b"sub report\n")

    result = runner.invoke(
        group,
        [
            "--group-out",
            str(group_target),
            "subcommand",
            str(sub_target),
        ],
        standalone_mode=False,
    )

    assert isinstance(result.exception, BadParameter)
    assert not group_target.exists()
    assert not sub_target.exists()


def test_publish_nested_group_levels_count_together(runner, tmp_path):
    outer_target = tmp_path / "outer.txt"
    inner_target = tmp_path / "inner.txt"

    @click.group()
    @click.option("--outer-out", type=_publish_file())
    def outer(outer_out):
        pass

    @outer.group()
    @click.option("--inner-out", type=_publish_file())
    def inner(inner_out):
        pass

    @inner.command()
    @click.argument("leaf_out", type=_publish_file())
    def leaf(leaf_out):
        leaf_out.write(b"leaf\n")

    result = runner.invoke(
        outer,
        [
            "--outer-out",
            str(outer_target),
            "inner",
            "--inner-out",
            str(inner_target),
            "leaf",
            str(tmp_path / "leaf.txt"),
        ],
        standalone_mode=False,
    )

    assert isinstance(result.exception, BadParameter)


def test_publish_chain_subcommands_count_together(runner, tmp_path):
    first_target = tmp_path / "one.txt"
    second_target = tmp_path / "two.txt"
    file_type = _publish_file()

    @click.group(chain=True)
    def chain():
        pass

    @chain.command("one")
    @click.argument("out", type=file_type)
    def one(out):
        out.write(b"one\n")

    @chain.command("two")
    @click.argument("out", type=file_type)
    def two(out):
        out.write(b"two\n")

    result = runner.invoke(
        chain,
        ["one", str(first_target), "two", str(second_target)],
        standalone_mode=False,
    )

    assert isinstance(result.exception, BadParameter)
    assert not first_target.exists()
    assert not second_target.exists()


def test_publish_single_binding_on_group_and_subcommand_succeeds(runner, tmp_path):
    sub_target = tmp_path / "sub.txt"

    @click.group()
    @click.option("--group-out", type=_publish_file())
    def group(group_out):
        # The group-level file is never opened.
        pass

    @group.command()
    @click.argument("sub_out", type=_publish_file())
    def subcommand(sub_out):
        sub_out.write(b"sub report\n")

    result = runner.invoke(group, ["subcommand", str(sub_target)])

    assert result.exit_code == 0
    assert sub_target.read_bytes() == b"sub report\n"
    assert not list(tmp_path.glob(".__atomic-write*"))


def test_publish_dash_value_rejected():
    file_type = _publish_file()

    with pytest.raises(BadParameter):
        file_type.convert("-", None, None)


def test_publish_dash_on_command_line_rejected(runner):
    @click.command()
    @click.argument("output", type=_publish_file())
    def cli(output):
        pass

    result = runner.invoke(cli, ["-"], standalone_mode=False)

    assert isinstance(result.exception, BadParameter)


def test_publish_file_stream_value_rejected():
    file_type = _publish_file()

    with pytest.raises(BadParameter):
        file_type.convert(io.BytesIO(b"report"), None, None)


def test_publish_conversion_outside_main_rejected(tmp_path):
    file_type = _publish_file()

    with pytest.raises(BadParameter):
        file_type.convert(str(tmp_path / "outside.txt"), None, None)


def test_publish_nested_main_with_different_targets_settles_separately(
    runner, tmp_path
):
    outer_target = tmp_path / "outer.txt"
    inner_target = tmp_path / "inner.txt"
    file_type = _publish_file()

    inner_cli = click.Command(
        "inner-audit",
        params=[click.Argument(["inner_out"], type=file_type)],
        callback=lambda inner_out: inner_out.write(b"INNER REPORT\n"),
    )

    @click.command()
    @click.argument("outer_out", type=file_type)
    def outer_cli(outer_out):
        outer_out.write(b"OUTER REPORT\n")
        inner_cli.main([str(inner_target)], standalone_mode=False)

    result = runner.invoke(outer_cli, [str(outer_target)], catch_exceptions=False)

    assert result.exit_code == 0
    assert result.exception is None
    assert outer_target.read_bytes() == b"OUTER REPORT\n"
    assert inner_target.read_bytes() == b"INNER REPORT\n"
    assert not list(tmp_path.glob(".__atomic-write*"))


def test_publish_sequential_calls_release_path(runner, tmp_path):
    target = tmp_path / "shared.txt"
    contents = iter([b"first report\n", b"second report\n"])

    @click.command()
    @click.argument("output", type=_publish_file())
    def cli(output):
        output.write(next(contents))

    for expected in (b"first report\n", b"second report\n"):
        result = runner.invoke(cli, [str(target)], catch_exceptions=False)
        assert result.exit_code == 0
        assert target.read_bytes() == expected

    assert not list(tmp_path.glob(".__atomic-write*"))


def test_publish_failed_call_releases_path_for_retry(runner, tmp_path):
    target = tmp_path / "shared.txt"
    target.write_bytes(b"GOOD OLD\n")
    should_fail = {"value": True}

    @click.command()
    @click.argument("output", type=_publish_file())
    def cli(output):
        output.write(b"NEW\n")
        if should_fail["value"]:
            raise RuntimeError("first attempt fails")

    failed = runner.invoke(cli, [str(target)])
    assert failed.exit_code == 1
    assert isinstance(failed.exception, RuntimeError)
    assert target.read_bytes() == b"GOOD OLD\n"

    # The path claim and temp file from the failed call are gone; a retry
    # with the same target can bind and publish.
    should_fail["value"] = False
    succeeded = runner.invoke(cli, [str(target)], catch_exceptions=False)
    assert succeeded.exit_code == 0
    assert succeeded.exception is None
    assert target.read_bytes() == b"NEW\n"
    assert not list(tmp_path.glob(".__atomic-write*"))


def test_publish_result_callback_exception_discards(runner, tmp_path):
    target = tmp_path / "report.txt"
    target.write_bytes(b"OLD\n")

    @click.group(invoke_without_command=True)
    @click.argument("output", type=_publish_file())
    def cli(output):
        output.write(b"NEW\n")

    @cli.result_callback()
    def fail_result(result, output):
        raise RuntimeError("result callback boom")

    result = runner.invoke(cli, [str(target)])

    assert result.exit_code == 1
    assert isinstance(result.exception, RuntimeError)
    assert target.read_bytes() == b"OLD\n"
    assert not list(tmp_path.glob(".__atomic-write*"))


def test_publish_concurrent_same_path_only_one_delivery(tmp_path):
    target = tmp_path / "shared-report.txt"
    target.write_bytes(b"OLD REPORT\n")

    first_writing = threading.Event()
    release_first = threading.Event()
    second_callback_ran = threading.Event()
    outcomes: dict[str, tuple[str, object]] = {}

    def build_cli(tag: str, block: bool, mark_ran: threading.Event | None):
        @click.command(name=f"audit-{tag}")
        @click.argument("output", type=_publish_file())
        def audit(output):
            if mark_ran is not None:
                mark_ran.set()
            output.write(f"REPORT-{tag}\n".encode())
            output.flush()
            if block:
                first_writing.set()
                assert release_first.wait(timeout=10)

        return audit

    first_cli = build_cli("first", block=True, mark_ran=None)
    second_cli = build_cli("second", block=False, mark_ran=second_callback_ran)

    def run(name: str, cli: click.Command) -> None:
        try:
            return_value = cli.main([str(target)], standalone_mode=False)
            outcomes[name] = ("ok", return_value)
        except BaseException as exc:  # captured so the test can assert
            outcomes[name] = ("error", exc)

    first_thread = threading.Thread(target=run, args=("first", first_cli))
    second_thread = threading.Thread(target=run, args=("second", second_cli))

    first_thread.start()
    assert first_writing.wait(timeout=10)

    # The first invocation has bound the absolute path and is blocked in
    # its write callback. The second must not block on the path lock.
    second_thread.start()
    second_thread.join(timeout=10)

    assert not second_thread.is_alive()
    assert outcomes["second"][0] == "error"
    assert isinstance(outcomes["second"][1], FileError)
    # Early rejection means the losing callback never runs.
    assert not second_callback_ran.is_set()
    # The winner has not published yet; the old report is untouched.
    assert target.read_bytes() == b"OLD REPORT\n"

    release_first.set()
    first_thread.join(timeout=10)

    assert not first_thread.is_alive()
    assert outcomes["first"][0] == "ok", outcomes.get("first")
    # The loser never overwrote the winner's file.
    assert target.read_bytes() == b"REPORT-first\n"
    assert not list(tmp_path.glob(".__atomic-write*"))


def test_publish_concurrent_different_paths_both_succeed(tmp_path):
    first_target = tmp_path / "one.txt"
    second_target = tmp_path / "two.txt"
    barrier = threading.Barrier(2)
    outcomes: dict[str, tuple[str, object]] = {}

    def build_cli(tag: str):
        @click.command(name=f"audit-{tag}")
        @click.argument("output", type=_publish_file())
        def audit(output):
            barrier.wait(timeout=10)
            output.write(f"REPORT-{tag}\n".encode())

        return audit

    def run(name: str, cli: click.Command, path):
        try:
            cli.main([str(path)], standalone_mode=False)
            outcomes[name] = ("ok", None)
        except BaseException as exc:  # captured for assertion
            outcomes[name] = ("error", exc)

    threads = [
        threading.Thread(target=run, args=("first", build_cli("first"), first_target)),
        threading.Thread(
            target=run, args=("second", build_cli("second"), second_target)
        ),
    ]

    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
        assert not thread.is_alive()

    assert outcomes["first"][0] == "ok", outcomes.get("first")
    assert outcomes["second"][0] == "ok", outcomes.get("second")
    assert first_target.read_bytes() == b"REPORT-first\n"
    assert second_target.read_bytes() == b"REPORT-second\n"
    assert not list(tmp_path.glob(".__atomic-write*"))
