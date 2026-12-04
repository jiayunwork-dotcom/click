(argument-files)=

# Argument Files

```{eval-rst}
.. currentmodule:: click
```

Commonly used parameters can be stored in a file and shared between
invocations. An argument that begins with `@` refers to a UTF-8 encoded
JSON file containing an array of strings. The file is read and its
contents replace the `@path` argument, as if the strings had been passed
directly. Files may refer to other files the same way.

Options that decide the scope of an operation, such as which account or
environment to target, should not be shareable. Mark them with
`direct_only=True` so they must always be typed by the operator.

```{contents}
:depth: 2
:local: true
```

## Enabling Expansion

Argument file expansion is disabled unless the root command or group
sets the `argfile_root` context setting. The value is a local directory,
and every referenced file must stay within it.

```python
import click


@click.command(context_settings={"argfile_root": "/path/to/config"})
@click.option("--name")
def cli(name):
    click.echo(name)
```

Given `/path/to/config/users.json`:

```json
["--name", "alice"]
```

The two invocations are equivalent:

```console
$ cli @users.json
alice
$ cli --name alice
alice
```

`argfile_root` is inherited by nested groups and commands. The command
and option definitions themselves are still fixed in code and are never
read from a file.

## Path Rules

- Top-level paths are relative to `argfile_root`.
- Paths inside a file are relative to the directory containing that
  file.
- Empty paths, absolute paths, and paths that resolve outside the root
  are rejected. This includes paths that escape through a symbolic link.
- Unreadable files, malformed JSON, and content that is not a JSON array
  of strings are rejected.
- Circular references are rejected.

Any violation raises {class}`~click.UsageError`, which exits with code
`2` in standalone mode and prevents every command callback from running.

## Escaping a Literal Argument

An argument beginning with `@@` is not expanded. The first `@` is
removed and the rest is processed as an ordinary argument.

```python
@click.command(context_settings={"argfile_root": "/path/to/config"})
@click.argument("value", required=False)
def cli(value):
    click.echo(value)
```

```console
$ cli @@users.json
@users.json
```

## Limits

To keep an invocation bounded:

- At most 32 distinct resolved paths are read. Referencing the same
  resolved path more than once reads it once and reuses the first
  result.
- At most 4096 strings are processed in total, counting the original
  arguments and every string produced by an expansion. Once the limit is
  reached, remaining arguments are passed through literally instead of
  being expanded, so the invocation still runs.

## Direct-Only Options

An option marked `direct_only`, together with every value it consumes,
must come from the direct command line. It is rejected if the option or
a value comes from an argument file. Both value options and flags
support it.

```python
@click.command(context_settings={"argfile_root": "/path/to/config"})
@click.option("--scope", direct_only=True)
@click.option("--name")
def cli(scope, name):
    click.echo(f"{scope}: {name}")
```

```console
$ cli --scope prod @users.json
prod: alice
```

A file containing `["--scope", "prod"]` is rejected even if a later
direct occurrence overrides the value. Inline values such as
`--scope=prod` and `-sprod` are checked too. An option that is not
explicitly provided still uses its environment variable, default map,
default, or prompt as usual.

The same checks apply to nested groups, including groups with
`chain=True`.

## Shell Completion

{meth}`~click.shell_completion.ShellComplete.get_completions` applies
the same file and source checks to the arguments before the cursor. When
they violate the rules, no completions are offered. The fragment under
the cursor only participates in completion; even when it looks like a
file reference, that file is never opened.

When `argfile_root` is not configured, arguments beginning with `@` are
treated as ordinary strings and completion behaves as before.
