# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Content-addressed, write-once storage of original files (ADR 0001)."""

from __future__ import annotations

import contextlib
import hashlib
import io
import os
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

from revcite.errors import BlobError
from revcite.hashing import CHUNK_SIZE, PREFIX, content_id, content_id_stream, is_content_id

__all__ = ["BlobSource", "BlobStore", "check_modes", "make_dir"]

BlobSource = bytes | str | os.PathLike[str] | BinaryIO
"""Bytes, a file path, or an open binary stream."""


class BlobStore:
    """Stores original files under ``<root>/<hex[:2]>/<hex>``. A stored blob never changes.

    Writes go to a temporary file in the same folder, are flushed to disk, and are then renamed
    into place atomically and made read-only. Writing the same content twice is a no-op.

    ``dir_mode`` and ``file_mode`` set the permissions of the folders and blobs it creates, for a
    store shared by several users of one group (see :func:`check_modes`). Without them, folders are
    created ``0o700`` (less the umask) and blobs ``0o444``.
    """

    def __init__(
        self, root: Path, *, dir_mode: int | None = None, file_mode: int | None = None
    ) -> None:
        """Use (and create if needed) the folder ``root``."""
        check_modes(dir_mode, file_mode)
        self._root = root
        self._tmp = root / ".tmp"
        self._dir_mode = dir_mode
        self._blob_mode = 0o444 if file_mode is None else file_mode & 0o444
        make_dir(root, dir_mode, parents=True)
        make_dir(self._tmp, dir_mode)

    @property
    def root(self) -> Path:
        """The folder that holds the blobs."""
        return self._root

    def path(self, rev_id: str) -> Path:
        """Return where the blob with identifier ``rev_id`` lives. Rejects malformed identifiers."""
        if not is_content_id(rev_id):
            raise ValueError(f"not a content identifier: {rev_id!r}")
        hex_digest = rev_id[len(PREFIX) :]
        return self._root / hex_digest[:2] / hex_digest

    def exists(self, rev_id: str) -> bool:
        """Tell whether the blob is stored."""
        return self.path(rev_id).is_file()

    def put(self, source: BlobSource) -> tuple[str, int]:
        """Store ``source`` and return ``(content_id, size_in_bytes)``."""
        if isinstance(source, bytes):
            return self._put_stream(io.BytesIO(source))
        if isinstance(source, str | os.PathLike):
            with Path(source).open("rb") as stream:
                return self._put_stream(stream)
        return self._put_stream(source)

    def delete(self, rev_id: str) -> bool:
        """Remove a blob (purge and garbage collection only). Return whether it existed."""
        target = self.path(rev_id)
        try:
            _remove(target)
        except FileNotFoundError:
            return False
        _fsync_dir(target.parent)
        return True

    def ids(self) -> Iterator[str]:
        """Every stored blob's identifier."""
        for folder in sorted(self._root.iterdir()):
            if folder.name.startswith(".") or not folder.is_dir():
                continue
            for item in sorted(folder.iterdir()):
                candidate = PREFIX + item.name
                if item.is_file() and is_content_id(candidate) and item.name[:2] == folder.name:
                    yield candidate

    def age_seconds(self, rev_id: str) -> float:
        """Seconds since the blob was written, by the file system's clock."""
        return time.time() - self.path(rev_id).stat().st_mtime

    def open(self, rev_id: str) -> BinaryIO:
        """Open a stored blob for reading."""
        try:
            return self.path(rev_id).open("rb")
        except FileNotFoundError as exc:
            raise BlobError(f"blob not found: {rev_id}") from exc

    def read(self, rev_id: str, *, verify: bool = True) -> bytes:
        """Return a blob's bytes, checking them against the identifier unless ``verify`` is off."""
        with self.open(rev_id) as stream:
            data = stream.read()
        if verify and content_id(data) != rev_id:
            raise BlobError(f"blob does not match its identifier: {rev_id}")
        return data

    def verify(self, rev_id: str) -> bool:
        """Re-hash a stored blob and tell whether it still matches its identifier."""
        with self.open(rev_id) as stream:
            found, _ = content_id_stream(stream)
        return found == rev_id

    def _put_stream(self, stream: BinaryIO) -> tuple[str, int]:
        digest = hashlib.sha256()
        size = 0
        fd, tmp_name = tempfile.mkstemp(dir=self._tmp)
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as out:
                while chunk := stream.read(CHUNK_SIZE):
                    digest.update(chunk)
                    out.write(chunk)
                    size += len(chunk)
                out.flush()
                os.fsync(out.fileno())
            rev_id = PREFIX + digest.hexdigest()
            final = self.path(rev_id)
            if final.exists():
                _remove(tmp)
                return rev_id, size
            make_dir(final.parent, self._dir_mode)
            tmp.chmod(self._blob_mode)
            try:
                tmp.replace(final)
            except PermissionError:  # pragma: no cover - Windows: target exists and is read-only
                if not final.exists():
                    raise
                _remove(tmp)
                return rev_id, size
            _fsync_dir(final.parent)
            return rev_id, size
        except BaseException:
            with contextlib.suppress(FileNotFoundError):
                _remove(tmp)
            raise


def check_modes(dir_mode: int | None, file_mode: int | None) -> None:
    """Refuse permissions that would lock the owner out or let anyone on the host write.

    ``dir_mode`` must give the owner ``rwx`` and may add group bits and the setgid bit, for example
    ``0o2770``. ``file_mode`` must give the owner ``rw`` and may add group bits, for example
    ``0o660``. Neither may give "others" write access.
    """
    if dir_mode is not None and (
        dir_mode & ~0o7777 or dir_mode & 0o700 != 0o700 or dir_mode & 0o002
    ):
        raise ValueError(
            f"dir_mode {dir_mode:#o} must give the owner rwx, stay within 0o7777 and not let "
            "others write"
        )
    if file_mode is not None and (
        file_mode & ~0o666 or file_mode & 0o600 != 0o600 or file_mode & 0o002
    ):
        raise ValueError(
            f"file_mode {file_mode:#o} must give the owner rw, stay within 0o666 and not let "
            "others write"
        )


def make_dir(path: Path, mode: int | None, *, parents: bool = False) -> None:
    """Create the folder ``path`` unless it exists.

    With ``mode`` None the folder is created ``0o700`` less the umask, as before. Otherwise the new
    folder gets exactly ``mode``, setgid bit included, whatever the umask: ``mkdir`` alone would
    apply the umask and, on Linux, ignore the setgid bit. A folder that already exists is left
    as it is: it may belong to another user of the group.
    """
    if mode is None:
        path.mkdir(mode=0o700, parents=parents, exist_ok=True)
        return
    if parents:
        path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.mkdir(mode=0o700)
    except FileExistsError:
        return
    path.chmod(mode)


def _remove(path: Path) -> None:
    """Delete a file, write-protected or not."""
    if os.name == "nt":  # pragma: no cover - Windows refuses to delete a read-only file
        path.chmod(0o600)
    path.unlink()


def _fsync_dir(path: Path) -> None:
    """Flush a directory entry to disk where the platform allows it."""
    if os.name == "nt":  # pragma: no cover - directories cannot be fsynced on Windows
        return
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
