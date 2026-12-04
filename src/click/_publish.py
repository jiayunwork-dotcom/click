"""Deferred, success-only publication for :class:`click.File`.

A :class:`~click.types.File` opened with ``publish_on_success=True`` writes
to a temporary file next to the destination but only replaces the
destination after the whole :meth:`~click.core.Command.main` invocation --
the command callback, the result callbacks that run and all context
cleanup -- has completed without an exception or an early ``ctx.exit()``.

At most one such parameter may bind a path per ``Command.main`` call.
Across calls (including calls in other threads of the same process), an
absolute path may only be bound by one still-active publication; a second
binding fails with :class:`~click.exceptions.FileError`.
"""

from __future__ import annotations

import os
import threading
import typing as t
from threading import local

from ._compat import _create_atomic_temp
from ._compat import _DeferredPublishFile
from ._compat import _wrap_io_open
from .exceptions import BadParameter
from .exceptions import FileError

if t.TYPE_CHECKING:
    from .core import Context
    from .core import Parameter
    from .types import File

_tls = local()

#: Absolute destination paths currently bound by an active publication.
#: Guarded by :data:`_path_lock`.
_active_paths: dict[str, Publication] = {}
_path_lock = threading.Lock()


def _absolute_path(value: str | os.PathLike[str]) -> str:
    return os.path.abspath(os.fspath(value))


def push_session(session: PublicationSession) -> None:
    """Make ``session`` the current publication session on this thread."""
    _tls.__dict__.setdefault("stack", []).append(session)


def pop_session(session: PublicationSession) -> None:
    """Remove ``session`` from this thread's session stack."""
    stack: list[PublicationSession] | None = getattr(_tls, "stack", None)

    if not stack:
        return

    try:
        if stack[-1] is session:
            stack.pop()
        else:
            stack.remove(session)
    except ValueError:
        pass


def current_session() -> PublicationSession | None:
    """Return the publication session for the active ``Command.main`` call,
    or ``None`` when conversion happens outside one."""
    stack: list[PublicationSession] | None = getattr(_tls, "stack", None)

    if stack:
        return stack[-1]

    return None


class Publication:
    """The single output path bound by one enabled parameter in one
    :class:`PublicationSession`."""

    def __init__(
        self,
        *,
        session: PublicationSession,
        target: str,
        param: Parameter | None,
        ctx: Context | None,
        file_type: File,
    ) -> None:
        self.session = session
        #: Absolute, symlink-free (by contract) final destination.
        self.target = target
        self.param = param
        self.ctx = ctx
        self.file_type = file_type

        self._tmp_filename: str | None = None
        self._file: _DeferredPublishFile | None = None
        self._claim_held = False
        self._settled = False

    @property
    def tmp_filename(self) -> str | None:
        return self._tmp_filename

    def claim(self) -> None:
        """Reserve :attr:`target` process-wide for this publication.

        Raises :class:`FileError` if another active publication already
        holds the path. The check-and-insert is atomic under the registry
        lock so concurrent threads cannot both win.
        """
        with _path_lock:
            existing = _active_paths.get(self.target)

            if existing is not None and existing is not self:
                raise FileError(
                    self.target,
                    hint=(
                        "output path is already bound by another running"
                        " command invocation"
                    ),
                )

            _active_paths[self.target] = self
            self._claim_held = True

    def release_claim(self) -> None:
        if not self._claim_held:
            return

        with _path_lock:
            if _active_paths.get(self.target) is self:
                del _active_paths[self.target]

        self._claim_held = False

    def open_file(self) -> _DeferredPublishFile:
        """Create the temporary file and return the deferred writer.

        Called on first IO for lazy files, or immediately when the
        parameter is not lazy.
        """
        if self._file is not None:
            return self._file

        binary = "b" in self.file_type.mode
        tmp_filename, fd = _create_atomic_temp(self.target, binary=binary)
        self._tmp_filename = tmp_filename

        underlying = _wrap_io_open(
            fd,
            self.file_type.mode,
            self.file_type.encoding,
            self.file_type.errors,
        )
        self._file = _DeferredPublishFile(underlying, tmp_filename, self.target)
        return self._file

    def _close_file(self) -> None:
        if self._file is not None:
            self._file.close()

    def commit(self) -> None:
        """Replace the target with the complete temporary file.

        A lazy file that was never opened has no temporary file; in that
        case nothing is delivered and the existing target is untouched.
        """
        if self._settled:
            return

        self._settled = True

        try:
            self._close_file()

            tmp_filename = self._tmp_filename

            if tmp_filename is None or not os.path.exists(tmp_filename):
                # The lazy file was never opened: there is no new report.
                return

            os.replace(tmp_filename, self.target)
            self._tmp_filename = None
        except BaseException:
            # A close/flush or replace failure must not leave a temp file
            # behind and must never touch the destination.
            self._remove_temp()
            raise

    def abort(self) -> None:
        """Discard this publication without touching the target."""
        if self._settled:
            return

        self._settled = True

        # Closing may flush and fail (for example a full disk); cleanup on
        # the discard path is best-effort and must not mask the original
        # outcome or leak the path claim.
        try:
            self._close_file()
        except OSError:
            pass

        self._remove_temp()
        self.release_claim()

    def _remove_temp(self) -> None:
        tmp_filename = self._tmp_filename

        if tmp_filename is not None:
            try:
                os.remove(tmp_filename)
            except OSError:
                pass
            self._tmp_filename = None

        # Defensive: the helper only ever creates one temp per publication.
        if self._file is not None:
            tmp = getattr(self._file, "_tmp_filename", None)

            if tmp and tmp != self._tmp_filename:
                try:
                    os.remove(tmp)
                except OSError:
                    pass


class PublicationSession:
    """Coordinates the at-most-one publish parameter of a single
    :meth:`Command.main` call, across every command/group/chain level."""

    def __init__(self) -> None:
        self.binding: Publication | None = None
        #: Depth of ``Command.invoke`` frames on this thread. A value above
        #: zero means a ``ctx.exit()`` running through resource cleanup is
        #: an early exit from a callback rather than the normal end of
        #: ``main``.
        self.invoke_depth = 0
        self._finalized = False

    def begin_invoke(self) -> None:
        self.invoke_depth += 1

    def end_invoke(self) -> None:
        self.invoke_depth -= 1

    def bind(
        self,
        value: str | os.PathLike[str],
        *,
        param: Parameter | None,
        ctx: Context | None,
        file_type: File,
    ) -> Publication:
        if self.binding is not None:
            raise BadParameter(
                "Only one option or argument using"
                " click.File(..., publish_on_success=True) may bind an"
                " output path in a single Command.main invocation, including"
                " parameters on groups, nested groups and chained"
                " subcommands.",
                ctx=ctx,
                param=param,
            )

        publication = Publication(
            session=self,
            target=_absolute_path(value),
            param=param,
            ctx=ctx,
            file_type=file_type,
        )
        # Raises FileError when another active call owns the same path.
        publication.claim()
        self.binding = publication
        return publication

    def finalize_after_close(self, exc_type: type[BaseException] | None) -> None:
        """Registered as a root-context after-close hook. Runs after every
        ``call_on_close`` / ``with_resource`` cleanup callback."""
        if self._finalized:
            return

        self._finalized = True

        if exc_type is not None or self.invoke_depth > 0:
            # An exception is unwinding, or ctx.exit() was called from
            # inside the callback tree. The output is void.
            self.abort()
            return

        self.commit()

    def commit(self) -> None:
        binding = self.binding

        if binding is None:
            return

        try:
            binding.commit()
        except OSError as e:
            # Publication.commit already closed the file and removed the
            # temporary file when the replace failed; release the path
            # claim and surface a Click FileError.
            raise FileError(binding.target, hint=e.strerror or str(e)) from e
        finally:
            binding.release_claim()

    def abort(self) -> None:
        if self.binding is not None:
            self.binding.abort()

    def dispose(self) -> None:
        """Called from ``Command.main``'s ``finally``. Settles a session
        whose after-close hook never ran (for example parsing failed before
        the root context was entered)."""
        if not self._finalized:
            self._finalized = True
            self.abort()
