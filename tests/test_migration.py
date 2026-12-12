# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Opening registries written by older versions of revcite (schema 1 to 4).

``tests/data/registry-v*.sql`` are dumps of registries made with the real code of each version.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

import pytest

from revcite import ManualClock, Registry, SchemaError
from revcite._schema import SCHEMA_VERSION
from revcite.adapters import MemoryAdapter

from .conftest import DAY, SECOND, T0

DATA = Path(__file__).parent / "data"
LATER = T0 + 30 * DAY


def old_registry(root: Path, version: int) -> Path:
    """A registry folder as revcite with this schema version left it. Returns the database."""
    root.mkdir()
    database = root / "registry.sqlite"
    conn = sqlite3.connect(database)
    conn.executescript((DATA / f"registry-v{version}.sql").read_text(encoding="utf-8"))
    conn.close()
    return database


def layout(database: Path) -> dict[str, list[tuple[object, ...]]]:
    """Every table's columns and every index, to compare two databases."""
    conn = sqlite3.connect(database)
    names = [row[0] for row in conn.execute("SELECT name FROM sqlite_master ORDER BY name")]
    out = {name: conn.execute(f"PRAGMA table_xinfo('{name}')").fetchall() for name in names}
    conn.close()
    return out


@pytest.mark.parametrize("version", [1, 2, 3, 4])
def test_a_real_old_registry_opens_and_works(tmp_path: Path, version: int) -> None:
    database = old_registry(tmp_path / "old", version)
    clock = ManualClock(LATER)
    store = MemoryAdapter("text")
    with Registry.open(tmp_path / "old", clock=clock) as reg:
        assert reg.verify_log().problems == ()
        assert reg.recover([store]).ok
        clock.advance(5 * SECOND)
        plan = reg.plan("specs", "new.pdf", b"new", text="a new text of some words")
        reg.register(plan, b"new")
        if version < 4:
            assert [rev.label for rev in reg.revisions("specs", "pump manual.pdf")] == ["A", "B"]
        assert reg.verify_log().problems == ()
    with Registry.open(tmp_path / "fresh", clock=clock):
        pass
    assert layout(database) == layout(tmp_path / "fresh" / "registry.sqlite")
    conn = sqlite3.connect(database)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 5
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    conn.close()


def test_migrated_links_say_who_decided(tmp_path: Path) -> None:
    old_registry(tmp_path / "old", 4)
    with Registry.open(tmp_path / "old", clock=ManualClock(LATER)) as reg:
        links = reg._store.list_links()
        found = {link.older or "": (link.state.value, link.origin) for link in links}
        assert found == {
            "auto.pdf": ("auto", "rule"),
            "undone.pdf": ("rejected", "person"),
            "rejected.pdf": ("rejected", "person"),
            "confirmed.pdf": ("confirmed", "person"),
            "confundone.pdf": ("rejected", "person"),
            "purged.pdf": ("rejected", None),
            "aborted.pdf": ("rejected", None),
            "pending.pdf": ("pending", None),
            "crashed.pdf": ("pending", None),
        }
        labels = [label.decision for label in reg.link_labels()]
        assert sorted(labels) == ["confirm", "confirm", "reject", "undo", "undo"]


def test_an_operation_pending_since_version_4_keeps_its_actor(tmp_path: Path) -> None:
    """The old row has no actor; the event logged in the same transaction does."""
    old_registry(tmp_path / "old", 4)
    with Registry.open(tmp_path / "old", clock=ManualClock(LATER)) as reg:
        (pending,) = reg.pending_operations()
        assert (pending.op, pending.actor, pending.decision_id) == ("link", "user-4", None)


@pytest.mark.parametrize("version", [1, 4])
def test_a_migration_is_all_or_nothing(
    tmp_path: Path, version: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    from revcite import store

    database = old_registry(tmp_path / "old", version)
    before = layout(database)

    def crash(conn: sqlite3.Connection, found: int) -> None:
        del conn, found
        raise KeyboardInterrupt

    monkeypatch.setattr(store, "_backfill", crash)
    with pytest.raises(KeyboardInterrupt):
        Registry.open(tmp_path / "old", clock=ManualClock(LATER))
    assert layout(database) == before
    conn = sqlite3.connect(database)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == version
    conn.close()
    monkeypatch.undo()
    with Registry.open(tmp_path / "old", clock=ManualClock(LATER)) as reg:
        assert reg.verify_log().ok


def test_two_processes_may_open_an_old_registry_at_once(tmp_path: Path) -> None:
    old_registry(tmp_path / "old", 4)
    start = threading.Barrier(4)
    problems: list[BaseException] = []

    def open_it() -> None:
        start.wait()
        try:
            with Registry.open(tmp_path / "old", clock=ManualClock(LATER)) as reg:
                assert reg.verify_log().ok
        except BaseException as exc:
            problems.append(exc)

    threads = [threading.Thread(target=open_it) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert problems == []


def test_opening_waits_for_a_process_that_is_writing(tmp_path: Path) -> None:
    """SQLite answers "locked" at once to a change of journal mode, whatever the busy timeout."""
    database = old_registry(tmp_path / "old", 4)
    other = sqlite3.connect(database, isolation_level=None, check_same_thread=False)
    other.execute("BEGIN IMMEDIATE")
    release = threading.Timer(0.3, other.execute, ["COMMIT"])
    release.start()
    with Registry.open(tmp_path / "old", clock=ManualClock(LATER)) as reg:
        assert reg.verify_log().ok
    release.join()
    other.close()


def test_opening_gives_up_when_the_lock_stays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("revcite.store.BUSY_SECONDS", 0)
    other = sqlite3.connect(old_registry(tmp_path / "old", 4), isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        Registry.open(tmp_path / "old", clock=ManualClock(LATER))
    other.close()


def test_an_unknown_fingerprint_is_still_refused(tmp_path: Path) -> None:
    database = old_registry(tmp_path / "old", 4)
    conn = sqlite3.connect(database)
    conn.execute("UPDATE meta SET value = 'future-v9' WHERE key = 'minhash'")
    conn.commit()
    conn.close()
    with pytest.raises(SchemaError, match="near-duplicate"):
        Registry.open(tmp_path / "old", clock=ManualClock(LATER))
