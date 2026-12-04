from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PySide6.QtWidgets import QMessageBox
from pytestqt.qtbot import QtBot

from app.models.metadata.metadata_structure import AboutXmlMod, CaseInsensitiveStr
from app.models.settings import Settings
from app.services.holding_jobs import HoldingRecord, read_batches
from app.utils.event_bus import EventBus
from app.views.holding_panel import HoldingPanel


@pytest.fixture
def holding_panel(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fresh_event_bus: None
) -> HoldingPanel:
    settings = Settings()
    instance = settings.instances[settings.current_instance]
    local, workshop = tmp_path / "Mods", tmp_path / "294100"
    local.mkdir()
    workshop.mkdir()
    instance.local_folder, instance.workshop_folder = str(local), str(workshop)
    instance.game_folder = str(tmp_path)
    instance.steam_client_integration = True
    settings.save = MagicMock()  # type: ignore[method-assign]
    source = local / "Test"
    (source / "About").mkdir(parents=True)
    (source / "About" / "About.xml").write_text(
        "<ModMetaData><name>Test</name><packageId>test.mod</packageId><supportedVersions><li>1.6</li></supportedVersions></ModMetaData>"
    )
    mod = AboutXmlMod(
        name="Test",
        package_id=CaseInsensitiveStr("test.mod"),
        _mod_path=source,
        supported_versions={"1.6"},
    )
    metadata = MagicMock()
    metadata.settings = settings
    metadata.game_version = "1.7.5028"
    metadata.mods_metadata = {str(source): mod}
    metadata.get_mod.side_effect = metadata.mods_metadata.get
    panel = HoldingPanel(metadata, lambda: set(), lambda: True, lambda: None)
    qtbot.addWidget(panel)
    monkeypatch.setattr("app.views.holding_panel.game_running", lambda: False)
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *args: QMessageBox.StandardButton.Ok
    )
    return panel


def test_enqueue_plans_exact_paths_without_touching_originals(
    holding_panel: HoldingPanel, monkeypatch: pytest.MonkeyPatch
) -> None:
    panel = holding_panel
    planned: list[HoldingRecord] = []
    monkeypatch.setattr(panel, "_start", planned.extend)
    panel.enqueue(list(panel.metadata.mods_metadata))
    assert len(planned) == 1
    assert Path(planned[0].retained).parent == Path(panel.folder.text())
    assert not planned[0].item.workshop and not planned[0].verified
    assert Path(planned[0].item.source).is_dir()
    assert not Path(planned[0].retained).exists()


def test_local_transfer_runs_in_background_and_stays_out_of_normal_catalogue(
    holding_panel: HoldingPanel, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    panel = holding_panel
    original = panel.metadata.mods_metadata.copy()
    monkeypatch.setattr(
        QMessageBox, "exec", lambda self: QMessageBox.StandardButton.Yes
    )
    with qtbot.waitSignal(EventBus().do_refresh_mods_lists, timeout=10000):
        panel.enqueue(list(original))
        assert panel.busy()
    assert not panel.busy()
    records = read_batches(panel.journals())
    assert records[0].state == "moved" and records[0].verified
    assert not Path(records[0].item.source).exists()
    assert Path(records[0].retained).is_dir()
    assert panel.metadata.mods_metadata == original
    assert panel.table.topLevelItemCount() == 1
    row = panel.table.topLevelItem(0)
    assert row is not None and row.text(0) == "Test"


def test_holding_catalogue_reads_unknown_copies_without_registering_playable_mods(
    holding_panel: HoldingPanel,
) -> None:
    panel = holding_panel
    root = Path(panel.folder.text()) / "Existing" / "About"
    root.mkdir(parents=True)
    root.joinpath("About.xml").write_text(
        "<ModMetaData><name>Existing</name><packageId>existing.mod</packageId></ModMetaData>"
    )
    before = panel.metadata.mods_metadata.copy()
    panel.refresh()
    assert panel.table.topLevelItemCount() == 1
    row = panel.table.topLevelItem(0)
    assert row is not None and row.text(0) == "Existing"
    assert panel.metadata.mods_metadata == before


@pytest.mark.parametrize("reason", ["active", "game", "live_root"])
def test_preflight_blocks_unsafe_batches(
    holding_panel: HoldingPanel, monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    panel = holding_panel
    records: list[HoldingRecord] = []
    monkeypatch.setattr(panel, "_start", records.extend)
    panel.enqueue(list(panel.metadata.mods_metadata))
    if reason == "active":
        monkeypatch.setattr(panel, "active", lambda: set(panel.metadata.mods_metadata))
    elif reason == "game":
        monkeypatch.setattr("app.views.holding_panel.game_running", lambda: True)
    else:
        panel.folder.setText(str(Path(records[0].item.source).parent))
    with pytest.raises(ValueError):
        panel._validate(tuple(record.item for record in records))


def test_setup_error_releases_steam_lock(
    holding_panel: HoldingPanel, monkeypatch: pytest.MonkeyPatch
) -> None:
    panel = holding_panel
    records: list[HoldingRecord] = []
    original_start = panel._start
    monkeypatch.setattr(panel, "_start", records.extend)
    panel.enqueue(list(panel.metadata.mods_metadata))
    record = records[0]
    workshop = Path(
        panel.settings.instances[panel.settings.current_instance].workshop_folder
    )
    source = workshop / "123"
    Path(record.item.source).rename(source)
    record.item = type(record.item)(str(source), "Test", "test.mod", "123", True)
    monkeypatch.setattr(
        QMessageBox, "exec", lambda self: QMessageBox.StandardButton.Yes
    )
    release = MagicMock()
    monkeypatch.setattr(panel, "release_steam", release)
    panel.settings.save.side_effect = OSError("cannot save")  # type: ignore[attr-defined]
    with pytest.raises(OSError):
        original_start(records)
    release.assert_called_once()
    assert not panel.busy()
