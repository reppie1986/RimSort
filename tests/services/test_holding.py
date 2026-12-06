"""Exercise Holding against temporary trees; never touch installed mods or Steam."""

from pathlib import Path
from queue import Queue
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import QCoreApplication

from app.services import holding_jobs, holding_transfer
from app.services.holding_jobs import HoldingRecord, HoldingWorker, read_batches
from app.services.holding_transfer import (
    HoldingItem,
    preserve,
    remove_local_original,
    tree_manifest,
    validate_destination,
    validate_source,
)


@pytest.fixture
def trees(tmp_path: Path) -> tuple[Path, Path, Path, HoldingItem]:
    local, workshop, holding = [
        tmp_path / name for name in ("Mods", "294100", "Holding")
    ]
    for root in (local, workshop):
        root.mkdir()
    source = local / "Original"
    (source / "About").mkdir(parents=True)
    (source / "Empty").mkdir()
    (source / "About" / "About.xml").write_bytes(b"mod metadata")
    (source / ".hidden").write_bytes(b"hidden data")
    return (
        local,
        workshop,
        holding,
        HoldingItem(str(source), "Original", "test.mod", "", False),
    )


def test_verified_copy_keeps_all_content_and_unique_names(
    trees: tuple[Path, Path, Path, HoldingItem],
) -> None:
    local, workshop, holding, item = trees
    first, manifest = preserve(item, holding, str(local), str(workshop), lambda: False)
    second, again = preserve(item, holding, str(local), str(workshop), lambda: False)
    assert first != second
    assert tree_manifest(first) == again == manifest == tree_manifest(Path(item.source))
    assert "Empty/" in manifest and ".hidden" in manifest
    assert not list(holding.glob(".rimsort-*"))


@pytest.mark.parametrize("failure", ["cancel", "copy", "changed", "collision"])
def test_failed_preservation_keeps_source_and_never_publishes_partial(
    trees: tuple[Path, Path, Path, HoldingItem],
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    local, workshop, holding, item = trees
    original = holding_transfer._copy_manifest

    def broken(
        source: Path,
        stage: Path,
        manifest: holding_transfer.Manifest,
        cancelled: object,
    ) -> None:
        original(source, stage, manifest, lambda: False)
        if failure == "copy":
            raise OSError("disk full")
        (source / "new.xml").write_text("changed")

    planned = holding / "Exact destination"
    if failure in {"copy", "changed"}:
        monkeypatch.setattr(holding_transfer, "_copy_manifest", broken)
    if failure == "collision":
        planned.mkdir(parents=True)
        (planned / "keep").write_text("existing")
    with pytest.raises((ValueError, OSError)):
        preserve(
            item,
            holding,
            str(local),
            str(workshop),
            lambda: failure == "cancel",
            planned,
        )
    assert Path(item.source).is_dir()
    assert not list(holding.glob(".rimsort-*"))
    if failure == "collision":
        assert (planned / "keep").read_text() == "existing"
    else:
        assert not planned.exists()


def test_roots_and_workshop_identity_are_enforced(
    trees: tuple[Path, Path, Path, HoldingItem],
) -> None:
    local, workshop, holding, item = trees
    for target in (local, local / "nested", local.parent, Path(local.anchor)):
        with pytest.raises(ValueError):
            validate_destination(target, [str(local), str(workshop)])
    assert validate_destination(holding, [str(local), str(workshop)]) == holding
    with pytest.raises(ValueError):
        validate_source(item, str(workshop), str(local))
    bad = HoldingItem(item.source, item.name, item.package_id, "123", True)
    with pytest.raises(ValueError):
        validate_source(bad, str(local), str(local))


def test_linked_files_are_rejected(trees: tuple[Path, Path, Path, HoldingItem]) -> None:
    local, workshop, holding, item = trees
    try:
        (Path(item.source) / "link").symlink_to(local.parent)
    except OSError:
        pytest.skip("Host does not allow creating symlinks")
    with pytest.raises(ValueError, match="link or special"):
        preserve(item, holding, str(local), str(workshop), lambda: False)
    assert Path(item.source).exists()


@pytest.mark.parametrize("changed", ["none", "source", "retained", "delete_error"])
def test_local_removal_requires_both_verified_trees_and_recovers_on_failure(
    trees: tuple[Path, Path, Path, HoldingItem],
    monkeypatch: pytest.MonkeyPatch,
    changed: str,
) -> None:
    local, workshop, holding, item = trees
    retained, manifest = preserve(
        item, holding, str(local), str(workshop), lambda: False
    )
    if changed in {"source", "retained"}:
        root = Path(item.source) if changed == "source" else retained
        (root / "changed").write_text("new content")
    if changed == "delete_error":
        monkeypatch.setattr(
            holding_transfer.shutil,
            "rmtree",
            MagicMock(side_effect=PermissionError("locked")),
        )
    if changed == "none":
        remove_local_original(
            item, retained, manifest, str(local), str(workshop), lambda: False
        )
        assert not Path(item.source).exists()
    else:
        with pytest.raises((ValueError, PermissionError)):
            remove_local_original(
                item, retained, manifest, str(local), str(workshop), lambda: False
            )
        assert Path(item.source).is_dir()
    assert retained.is_dir()


def make_worker(
    trees: tuple[Path, Path, Path, HoldingItem], monkeypatch: pytest.MonkeyPatch
) -> HoldingWorker:
    local, workshop, holding, item = trees
    source = workshop / "12345"
    Path(item.source).rename(source)
    item = HoldingItem(str(source), item.name, item.package_id, source.name, True)
    worker = HoldingWorker(
        [HoldingRecord(item)],
        str(holding),
        str(local),
        str(workshop),
        local.parent / "journals",
        "unused",
    )
    monkeypatch.setattr(worker, "_guard", lambda items: None)
    return worker


def test_worker_only_unsubscribes_verified_workshop_copies_and_records_outcome(
    trees: tuple[Path, Path, Path, HoldingItem],
    monkeypatch: pytest.MonkeyPatch,
    qapp: QCoreApplication,
) -> None:
    worker = make_worker(trees, monkeypatch)
    rejected = HoldingItem(
        str(trees[1] / "999"), "Missing", "test.missing", "999", True
    )
    worker.records.append(HoldingRecord(rejected))
    calls: list[str] = []

    def fake_unsubscribe(records: list[HoldingRecord]) -> None:
        calls.extend(record.item.workshop_id for record in records)
        for record in records:
            assert record.verified
            assert tree_manifest(Path(record.retained)) == record.manifest
            worker._state(record, "unsubscribed")

    monkeypatch.setattr(worker, "_unsubscribe", fake_unsubscribe)
    worker.run()
    assert calls == ["12345"]
    saved = read_batches(worker.journal.parent)
    assert [record.state for record in saved] == ["unsubscribed", "failed"]
    assert not Path(saved[0].item.source).exists()
    assert tree_manifest(Path(saved[0].retained)) == saved[0].manifest


def test_explicit_retry_rechecks_preserved_files_before_steam(
    trees: tuple[Path, Path, Path, HoldingItem],
    monkeypatch: pytest.MonkeyPatch,
    qapp: QCoreApplication,
) -> None:
    worker = make_worker(trees, monkeypatch)
    unsub = MagicMock()
    monkeypatch.setattr(worker, "_unsubscribe", unsub)
    worker.run()
    assert unsub.call_count == 1
    unsub.reset_mock()
    record = worker.records[0]
    (Path(record.retained) / "changed").write_text("altered")
    record.state = "queued"
    worker.run()
    unsub.assert_not_called()
    assert record.state == "failed"
    assert Path(record.item.source).exists()


def test_cancellation_before_copy_never_dispatches_steam(
    trees: tuple[Path, Path, Path, HoldingItem],
    monkeypatch: pytest.MonkeyPatch,
    qapp: QCoreApplication,
) -> None:
    worker = make_worker(trees, monkeypatch)
    monkeypatch.setattr(
        worker, "_guard", MagicMock(side_effect=InterruptedError("cancelled"))
    )
    unsub = MagicMock()
    monkeypatch.setattr(worker, "_unsubscribe", unsub)
    worker.run()
    unsub.assert_not_called()
    assert worker.records[0].state == "interrupted"
    assert Path(worker.records[0].item.source).exists()


def test_invalid_journal_is_not_treated_as_verified(tmp_path: Path) -> None:
    (tmp_path / "broken.json").write_text('{"version": 2}')
    with pytest.raises(ValueError, match="Unsupported"):
        holding_jobs.read_batches(tmp_path)


@pytest.mark.parametrize(
    "outcome",
    ["unknown", "changed_source", "changed_backup", "active", "missing", "locked"],
)
def test_workshop_cleanup_preserves_unconfirmed_changed_or_active_sources(
    trees: tuple[Path, Path, Path, HoldingItem],
    monkeypatch: pytest.MonkeyPatch,
    qapp: QCoreApplication,
    outcome: str,
) -> None:
    worker = make_worker(trees, monkeypatch)
    source = Path(worker.records[0].item.source)

    def fake_unsubscribe(records: list[HoldingRecord]) -> None:
        record = records[0]
        worker._state(
            record, "unsubscribe_unknown" if outcome == "unknown" else "unsubscribed"
        )
        if outcome in {"changed_source", "changed_backup"}:
            root = source if outcome == "changed_source" else Path(record.retained)
            (root / "changed.xml").write_text("new content")
        elif outcome == "active":
            monkeypatch.setattr(
                worker, "_guard", MagicMock(side_effect=ValueError("Now active"))
            )
        elif outcome == "missing":
            holding_transfer.shutil.rmtree(source)  # Steam already cleaned up.
        elif outcome == "locked":
            monkeypatch.setattr(
                holding_transfer.shutil,
                "rmtree",
                MagicMock(side_effect=PermissionError("locked")),
            )

    monkeypatch.setattr(worker, "_unsubscribe", fake_unsubscribe)
    worker.run()
    record = read_batches(worker.journal.parent)[0]
    assert Path(record.retained).is_dir()
    if outcome == "missing":
        assert not source.exists() and record.state == "unsubscribed"
    else:
        assert source.is_dir()
        assert record.state == (
            "unsubscribe_unknown" if outcome == "unknown" else "cleanup_pending"
        )


@pytest.mark.parametrize("confirmed", [True, False])
def test_process_events_persist_honest_outcomes(
    trees: tuple[Path, Path, Path, HoldingItem],
    monkeypatch: pytest.MonkeyPatch,
    qapp: QCoreApplication,
    confirmed: bool,
) -> None:
    worker = make_worker(trees, monkeypatch)
    events: Queue[dict[str, str]] = Queue()
    process = MagicMock()
    process.is_alive.return_value = False
    events.put({"kind": "account", "account": "456"})
    events.put({"kind": "requested", "id": "12345"})
    if confirmed:
        events.put({"kind": "confirmed", "id": "12345"})
    events.put({"kind": "done"})
    queue_wrapper = MagicMock()
    queue_wrapper.get.side_effect = events.get
    context = MagicMock()
    context.Queue.return_value = queue_wrapper
    context.Process.return_value = process
    monkeypatch.setattr(
        holding_jobs.multiprocessing, "get_context", lambda method: context
    )
    record = worker.records[0]
    record.state = "unsubscribe_pending"
    worker._unsubscribe([record])
    saved = read_batches(worker.journal.parent)[0]
    assert saved.account == "456"
    assert saved.state == ("unsubscribed" if confirmed else "unsubscribe_unknown")
    process.start.assert_called_once()
    process.terminate.assert_not_called()
