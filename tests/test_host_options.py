# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Options for hosts that run revcite inside a larger system (ADR 0012).

Shared folder permissions, registering without keeping the original file, purging one of several
documents that hold the same bytes, and long document ids.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from revcite import Decision, Locator, ManualClock, Registry, SharedContent
from revcite.adapters import MemoryAdapter
from revcite.blobs import BlobStore, check_modes, make_dir
from revcite.registry import _create_file

from .conftest import SECOND

DELAY = 2 * SECOND
SHARED_DIR = 0o2770
SHARED_FILE = 0o660


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


@pytest.fixture
def strict_umask() -> Iterator[None]:
    """A umask that would make every new file private, as a service's often does."""
    old = os.umask(0o077)
    try:
        yield
    finally:
        os.umask(old)


# -- R1: permissions for a registry shared by the users of one group --------------------------


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_shared_modes_apply_to_everything_created(tmp_path: Path, strict_umask: None) -> None:
    root = tmp_path / "kb" / "revcite"
    with Registry.open(root, dir_mode=SHARED_DIR, file_mode=SHARED_FILE) as reg:
        reg.register(reg.plan("kb", "spec.pdf", b"rev A"), b"rev A")
        rev_id = reg.revisions("kb", "spec.pdf")[0].rev_id
        assert rev_id is not None
        blob = reg.blobs.path(rev_id)
        assert _mode(root) == SHARED_DIR
        assert _mode(root / "blobs") == SHARED_DIR
        assert _mode(root / "blobs" / ".tmp") == SHARED_DIR
        assert _mode(blob.parent) == SHARED_DIR
        assert _mode(blob) == 0o440
        assert _mode(root / "registry.sqlite") == SHARED_FILE
        for journal in ("registry.sqlite-wal", "registry.sqlite-shm"):
            if (root / journal).exists():
                assert _mode(root / journal) == SHARED_FILE


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_without_modes_a_new_registry_stays_private(tmp_path: Path) -> None:
    umask = os.umask(0o022)
    os.umask(umask)
    with Registry.open(tmp_path / "r") as reg:
        reg.register(reg.plan("kb", "spec.pdf", b"rev A"), b"rev A")
        rev_id = reg.revisions("kb", "spec.pdf")[0].rev_id
        assert rev_id is not None
        assert _mode(reg.blobs.path(rev_id)) == 0o444
        assert _mode(tmp_path / "r") == 0o700 & ~umask
        assert _mode(tmp_path / "r" / "blobs") == 0o700 & ~umask


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_an_existing_folder_keeps_its_mode(tmp_path: Path) -> None:
    root = tmp_path / "r"
    root.mkdir()
    root.chmod(0o750)
    make_dir(root, SHARED_DIR)
    assert _mode(root) == 0o750
    store = BlobStore(root / "blobs", dir_mode=SHARED_DIR)
    assert _mode(store.root) == SHARED_DIR


@pytest.mark.parametrize(
    ("dir_mode", "file_mode"),
    [
        (0o777, None),  # others may write
        (0o070, None),  # the owner is locked out
        (0o10700, None),  # not a permission bit
        (None, 0o755),  # executable files
        (None, 0o400),  # the owner cannot write
        (None, 0o662),  # others may write
    ],
)
def test_unsafe_modes_are_refused(
    tmp_path: Path, dir_mode: int | None, file_mode: int | None
) -> None:
    with pytest.raises(ValueError, match="_mode"):
        check_modes(dir_mode, file_mode)
    with pytest.raises(ValueError, match="_mode"):
        Registry.open(tmp_path / "r", dir_mode=dir_mode, file_mode=file_mode)
    assert not (tmp_path / "r").exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_a_database_created_meanwhile_is_left_alone(tmp_path: Path) -> None:
    root = tmp_path / "r"
    root.mkdir()
    with Registry.open(root):
        pass
    before = _mode(root / "registry.sqlite")
    with Registry.open(root, dir_mode=SHARED_DIR, file_mode=SHARED_FILE):
        pass
    assert _mode(root / "registry.sqlite") == before


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_create_file_leaves_a_file_another_process_made(tmp_path: Path) -> None:
    made = tmp_path / "registry.sqlite"
    made.write_bytes(b"")
    made.chmod(0o640)
    _create_file(made, SHARED_FILE)
    assert _mode(made) == 0o640
    fresh = tmp_path / "fresh.sqlite"
    _create_file(fresh, SHARED_FILE)
    assert _mode(fresh) == SHARED_FILE


_SECOND_USER = """
import sys
from revcite import Registry
root, step = sys.argv[1], sys.argv[2]
with Registry.open(root, dir_mode=0o2770, file_mode=0o660) as reg:
    if step == "first":
        reg.register(reg.plan("kb", "a.pdf", b"first user"), b"first user")
    else:
        reg.register(reg.plan("kb", "b.pdf", b"second user"), b"second user")
        report = reg.purge("kb", "a.pdf")
        assert report.blobs_deleted == 1, report
"""


@pytest.mark.skipif(
    os.name == "nt" or os.geteuid() != 0, reason="needs root to act as two users of one group"
)
def test_two_users_of_one_group_share_a_registry() -> None:
    """One user creates the registry; another one of the same group writes, purges and removes it.

    Run as root on a test machine (the Noot8 rig); skipped elsewhere. The two users and the group
    are numeric ids that need no account.
    """
    group, first, second = 61000, 61001, 61002
    base = Path(tempfile.mkdtemp())
    try:
        base.chmod(0o711)
        shared = base / "kb"
        shared.mkdir()
        os.chown(shared, 0, group)
        shared.chmod(SHARED_DIR)
        root = shared / "revcite"
        env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
        for user, step in ((first, "first"), (second, "second")):
            subprocess.run(  # noqa: S603 - our own interpreter and script
                [sys.executable, "-c", _SECOND_USER, str(root), step],
                check=True,
                env=env,
                user=user,
                group=group,
                extra_groups=[group],
                umask=0o077,
            )
        subprocess.run(  # noqa: S603 - our own interpreter and script
            [sys.executable, "-c", f"import shutil; shutil.rmtree({str(root)!r})"],
            check=True,
            user=second,
            group=group,
            extra_groups=[group],
        )
        assert not root.exists()
    finally:
        shutil.rmtree(base)


# -- R2: registering without keeping the original file ----------------------------------------


def test_originals_none_hashes_and_keeps_nothing(tmp_path: Path, clock: ManualClock) -> None:
    store = MemoryAdapter("text")
    with Registry.open(tmp_path / "r", clock=clock, switch_delay_ms=DELAY, originals="none") as reg:
        assert reg.originals == "none"
        first = reg.register(reg.plan("kb", "spec.pdf", b"rev A"), b"rev A")
        assert first.rev_id is not None
        assert not first.blob_present
        assert reg.plan("kb", "spec.pdf", b"rev A").decision == Decision.IDENTICAL
        txn = reg.begin(reg.plan("kb", "spec.pdf", b"rev B"), b"rev B", [store])
        unit = txn.unit_payload(Locator(page=1, chunk=0), unit_hash="b0")
        store.write(unit.unit_id, {"text": "rev B", **unit.fields})
        second = txn.commit()
        assert not second.blob_present
        assert [rev.seq for rev in reg.revisions("kb", "spec.pdf")] == [1, 2]
        assert list(reg.blobs.ids()) == []
        report = reg.purge("kb", "spec.pdf", [store])
        assert (report.revisions, report.blobs_deleted) == (2, 0)
        assert reg.document("kb", "spec.pdf") is None
        assert reg.verify_log().ok


def test_originals_can_stop_being_kept(tmp_path: Path) -> None:
    root = tmp_path / "r"
    with Registry.open(root) as reg:
        kept = reg.register(reg.plan("kb", "spec.pdf", b"rev A"), b"rev A")
    with Registry.open(root, originals="none") as reg:
        hashed = reg.register(reg.plan("kb", "spec.pdf", b"rev B"), b"rev B")
        assert kept.blob_present
        assert not hashed.blob_present
        assert kept.rev_id is not None
        assert list(reg.blobs.ids()) == [kept.rev_id]
        assert reg.purge("kb", "spec.pdf").blobs_deleted == 1
        assert list(reg.blobs.ids()) == []


def test_originals_must_be_keep_or_none(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="originals"):
        Registry.open(tmp_path / "r", originals="some")  # type: ignore[arg-type]


# -- R3: purging one of several documents that hold the same bytes ----------------------------


@pytest.mark.parametrize("originals", ["keep", "none"])
def test_purge_keeps_content_other_documents_hold(tmp_path: Path, originals: str) -> None:
    with Registry.open(tmp_path / "r", originals=originals) as reg:  # type: ignore[arg-type]
        reg.register(reg.plan("kb", "share/a.pdf", b"same bytes"), b"same bytes")
        twin = reg.plan("kb", "share/copy/a.pdf", b"same bytes")
        assert twin.decision == Decision.DUPLICATE_OF
        reg.register(twin, b"same bytes", confirm=True)
        shared = reg.revisions("kb", "share/a.pdf")[0].rev_id
        assert shared is not None

        report = reg.purge("kb", "share/a.pdf", on_shared="keep_content")
        assert report.kept_files == (shared,)
        assert (report.also_purged, report.blobs_deleted) == ((), 0)
        assert reg.document("kb", "share/a.pdf") is None
        assert reg.document("kb", "share/copy/a.pdf") is not None
        assert reg.blobs.exists(shared) is (originals == "keep")

        last = reg.purge("kb", "share/copy/a.pdf")
        assert last.blobs_deleted == (1 if originals == "keep" else 0)
        assert list(reg.blobs.ids()) == []
        assert reg.verify_log().ok


def test_keep_content_on_a_document_that_shares_nothing(registry: Registry) -> None:
    registry.register(registry.plan("kb", "a.pdf", b"alone"), b"alone")
    report = registry.purge("kb", "a.pdf", on_shared="keep_content")
    assert (report.kept_files, report.blobs_deleted) == ((), 1)


def test_purge_still_raises_by_default(registry: Registry) -> None:
    registry.register(registry.plan("kb", "a", b"same"), b"same")
    registry.register(registry.plan("kb", "b", b"same"), b"same", confirm=True)
    with pytest.raises(SharedContent):
        registry.purge("kb", "a")


def test_on_shared_rules(registry: Registry) -> None:
    registry.register(registry.plan("kb", "a", b"x"), b"x")
    with pytest.raises(ValueError, match="exclude each other"):
        registry.purge("kb", "a", include_duplicates=True, on_shared="keep_content")
    with pytest.raises(ValueError, match="on_shared"):
        registry.purge("kb", "a", on_shared="skip")  # type: ignore[arg-type]
    assert registry.document("kb", "a") is not None


# -- R4: long document ids ---------------------------------------------------------------------


def test_document_ids_up_to_4096_bytes(registry: Registry) -> None:
    deep = "/".join(["cartella-di-progetto"] * 195)[:4092] + ".pdf"
    assert len(deep.encode()) == 4096
    revision = registry.register(registry.plan("kb", deep, b"deep"), b"deep")
    assert registry.revisions("kb", deep) == [revision]
    with pytest.raises(ValueError, match="4096"):
        registry.plan("kb", deep + "x", b"deeper")
