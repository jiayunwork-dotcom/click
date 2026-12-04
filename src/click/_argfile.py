"""Support for expanding arguments read from JSON files.

A parameter beginning with ``@`` refers to a UTF-8 encoded JSON file
containing an array of strings. The file is read and its contents take
the place of the parameter. Files may refer to other files the same way,
as long as all paths stay within a configured root directory.

This module is private to Click. Public integration points are the
``argfile_root`` context setting and the ``direct_only`` option flag.
"""

from __future__ import annotations

import collections.abc as cabc
import os
import typing as t
from gettext import gettext as _

from .exceptions import UsageError

if t.TYPE_CHECKING:
    from .core import Context

#: Maximum number of distinct resolved paths read during one invocation.
MAX_ARG_FILES = 32

#: Maximum number of strings processed during one invocation, counting
#: the original arguments and every string produced by an expansion.
MAX_ARG_STRINGS = 4096


class ArgfileError(UsageError):
    """Raised when an argument file cannot be expanded."""


class DirectOnlyError(UsageError):
    """Raised when an option marked ``direct_only`` is provided through
    an argument file instead of directly on the command line.
    """


class Token(str):
    """A parsed argument string with information about its origin.

    Instances behave exactly like :class:`str`. The :attr:`direct` flag
    tells whether the argument was provided directly (``True``) or came
    from an argument file (``False``).
    """

    __slots__ = ("direct",)

    def __new__(cls, value: str, *, direct: bool = True) -> Token:
        self = super().__new__(cls, value)
        self.direct = direct
        return self


class ArgfileExpander:
    """Expand ``@path`` arguments within a single invocation.

    One expander is created for the root :class:`~click.Context` and
    shared by every nested context. It enforces the read and string
    limits and caches file contents so repeated references are only read
    once.

    :param root: Directory that all referenced files must stay within.
    """

    def __init__(self, root: str | os.PathLike[str]) -> None:
        #: Absolute, normalized location of the root directory.
        self.root = os.path.realpath(root)
        #: Resolved path to the parsed contents of each read file.
        self._cache: dict[str, list[str]] = {}
        #: Resolved paths of files currently being expanded.
        self._active: set[str] = set()
        #: Number of distinct resolved paths read.
        self.path_count = 0
        #: Number of strings processed so far.
        self.string_count = 0

    def expand(self, args: cabc.Sequence[str], base: str | None = None) -> list[str]:
        """Return ``args`` with every ``@path`` argument expanded.

        The returned strings are :class:`Token` instances carrying their
        origin, which is transparent to code that treats them as plain
        strings.

        :param args: Arguments to process.
        :param base: Directory that relative references resolve against.
            Defaults to the root for the arguments passed to the root
            command; nested references use the directory of the file they
            were found in.
        """
        if base is None:
            base = self.root

        out: list[str] = []

        for arg in args:
            if not isinstance(arg, Token):
                arg = Token(arg, direct=True)

            if self.string_count >= MAX_ARG_STRINGS:
                # The string budget is exhausted. Keep working, but do
                # not expand anything else.
                out.append(arg)
                continue

            self.string_count += 1

            if arg.startswith("@@"):
                # Escaped reference: drop one "@" and treat the rest as
                # an ordinary argument, preserving its origin.
                out.append(Token(arg[1:], direct=arg.direct))
            elif arg.startswith("@"):
                out.extend(self._expand_reference(arg, base))
            else:
                out.append(arg)

        return out

    def _expand_reference(self, token: Token, base: str) -> list[str]:
        reference = token[1:]
        self._check_path(reference)

        path = self._resolve_path(os.path.join(base, reference))

        if path in self._active:
            raise ArgfileError(
                _("Circular reference to argument file {path!r}.").format(
                    path=reference
                )
            )

        if path in self._cache:
            # Repeated references use the contents read the first time.
            values = self._cache[path]
        else:
            if self.path_count >= MAX_ARG_FILES:
                raise ArgfileError(
                    _(
                        "Argument file limit exceeded: at most {limit}"
                        " different files may be read in one invocation."
                    ).format(limit=MAX_ARG_FILES)
                )

            values = self._read_file(path, reference)
            self._cache[path] = values
            self.path_count += 1

        self._active.add(path)

        try:
            # References inside this file resolve against its directory.
            # Everything read from a file is marked indirect, including
            # options and their values, so ``direct_only`` can reject it.
            nested = [Token(value, direct=False) for value in values]
            return self.expand(nested, base=os.path.dirname(path))
        finally:
            self._active.discard(path)

    def _check_path(self, reference: str) -> None:
        if not reference:
            raise ArgfileError(_("Empty argument file path."))

        if os.path.isabs(reference):
            raise ArgfileError(
                _("Argument file path {path!r} must be relative.").format(
                    path=reference
                )
            )

    def _resolve_path(self, candidate: str) -> str:
        path = os.path.realpath(candidate)

        try:
            within = os.path.commonpath([self.root, path]) == self.root
        except ValueError:
            # Different drives on Windows, for example, have no common
            # path and are therefore outside the root.
            within = False

        if not within:
            raise ArgfileError(
                _("Argument file path {path!r} resolves outside the root.").format(
                    path=path
                )
            )

        return path

    def _read_file(self, path: str, reference: str) -> list[str]:
        import json

        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except OSError as e:
            raise ArgfileError(
                _("Could not read argument file {path!r}: {error}.").format(
                    path=reference, error=e.strerror or str(e)
                )
            ) from e
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            raise ArgfileError(
                _(
                    "Argument file {path!r} does not contain valid JSON: {error}."
                ).format(path=reference, error=str(e))
            ) from e

        if not isinstance(data, list) or not all(
            isinstance(item, str) for item in data
        ):
            raise ArgfileError(
                _(
                    "Argument file {path!r} must contain a JSON array of strings."
                ).format(path=reference)
            )

        return t.cast("list[str]", data)


def get_expander(ctx: Context) -> ArgfileExpander | None:
    """Return the shared expander for an invocation, creating it on first
    use. Return ``None`` when ``argfile_root`` is not configured.
    """
    if ctx.argfile_root is None:
        return None

    root = ctx.find_root()

    if root._argfile_expander is None:
        root._argfile_expander = ArgfileExpander(ctx.argfile_root)

    return root._argfile_expander
