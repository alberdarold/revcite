# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import stat
from pathlib import Path
from typing import BinaryIO, cast

import pytest

from revcite.blobs import BlobStore
from revcite.errors import BlobError
from revcite.hashing import content_id


def test_put_and_read(tmp_path: Path) -> None:
    store = BlobStore(tmp_path / "blobs")
    rev_id, size = store.put(b"hello")
    assert (rev_id, size) == (content_id(b"hello"), 5)
    assert store.exists(rev_id)
    assert store.read(rev_id) == b"hello"
    path = store.path(rev_id)
    hex_digest = rev_id.removeprefix("sha256:")
    assert path == tmp_path / "blobs" / hex_digest[:2] / hex_digest
    assert stat.S_IMODE(path.stat().st_mode) == 0o444
    assert store.root == tmp_path / "blobs"


def test_put_twice_is_a_no_op(tmp_path: Path) -> None:
    store = BlobStore(tmp_path)
    assert store.put(b"same") == store.put(b"same")
    assert list((tmp_path / ".tmp").iterdir()) == []


def test_put_from_path_and_stream(tmp_path: Path) -> None:
    source = tmp_path / "spec.pdf"
    source.write_bytes(b"%PDF-1.7 not really")
    store = BlobStore(tmp_path / "blobs")
    from_path = store.put(source)
    from_str = store.put(str(source))
    with source.open("rb") as stream:
        from_stream = store.put(stream)
    assert from_path == from_str == from_stream


def test_malformed_identifiers_are_rejected(tmp_path: Path) -> None:
    store = BlobStore(tmp_path)
    for bad in ("sha256:../../x", "abc", "sha256:" + "0" * 63):
        with pytest.raises(ValueError, match="not a content identifier"):
            store.path(bad)


def test_missing_blob(tmp_path: Path) -> None:
    store = BlobStore(tmp_path)
    with pytest.raises(BlobError, match="not found"):
        store.read(content_id(b"never stored"))


def test_corruption_is_detected(tmp_path: Path) -> None:
    store = BlobStore(tmp_path)
    rev_id, _ = store.put(b"original")
    path = store.path(rev_id)
    path.chmod(0o644)
    path.write_bytes(b"tampered")
    assert not store.verify(rev_id)
    with pytest.raises(BlobError, match="does not match"):
        store.read(rev_id)
    assert store.read(rev_id, verify=False) == b"tampered"
    path.write_bytes(b"original")
    assert store.verify(rev_id)


class _Exploding:
    def read(self, _size: int = -1) -> bytes:
        raise OSError("disk on fire")


def test_failed_write_leaves_no_temporary_file(tmp_path: Path) -> None:
    store = BlobStore(tmp_path)
    with pytest.raises(OSError, match="disk on fire"):
        store.put(cast(BinaryIO, _Exploding()))
    assert list((tmp_path / ".tmp").iterdir()) == []
