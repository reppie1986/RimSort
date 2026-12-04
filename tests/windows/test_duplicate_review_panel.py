from pathlib import Path
from unittest.mock import MagicMock

from PySide6.QtWidgets import QTreeWidgetItem
from pytestqt.qtbot import QtBot

from app.models.instance import Instance
from app.models.metadata.metadata_structure import ModType
from app.models.settings import Settings
from app.services.duplicate_review import DuplicateReviewStore
from app.windows.duplicate_review_panel import COPY_ROLE, DuplicateReviewPanel
from tests.services.test_duplicate_review import make_copy


def first_group(panel: DuplicateReviewPanel) -> QTreeWidgetItem:
    item = panel.tree.topLevelItem(0)
    assert item is not None
    return item


def test_review_sort_bulk_flags_hidden_context_and_explicit_preference(
    qtbot: QtBot, tmp_path: Path, mock_metadata_controller: MagicMock
) -> None:
    controller = mock_metadata_controller
    settings = Settings()
    settings.instances = {"Review": Instance(name="Review")}
    settings.current_instance = "Review"
    controller.settings = settings
    a = make_copy(tmp_path / "Zulu", "z.mod", ModType.STEAM_WORKSHOP)
    b = make_copy(tmp_path / "Zulu local", "z.mod")
    c = make_copy(tmp_path / "Alpha", "a.mod", ModType.STEAM_WORKSHOP)
    d = make_copy(tmp_path / "Alpha local", "a.mod")
    controller.mods_metadata = {m.uuid: m for m in (a, b, c, d)}
    panel = DuplicateReviewPanel(controller, lambda: {b.uuid})
    qtbot.addWidget(panel)
    assert panel.tree.topLevelItemCount() == 2
    assert first_group(panel).text(0) == "Alpha"
    panel.sort.setCurrentIndex(1)
    assert first_group(panel).text(0) == "Zulu"
    panel.local.setChecked(False)
    assert first_group(panel).childCount() == 1
    assert "1 hidden" in first_group(panel).text(3)
    first_group(panel).setSelected(True)
    panel.show_details()
    assert str(b.mod_path) in panel.details.toPlainText()
    panel.tree.selectAll()
    panel.save_review()
    assert len(panel.store.records) == 2
    assert {r["state"] for r in panel.store.records.values()} == {"resolved"}
    panel.hide_resolved.setChecked(True)
    assert panel.tree.topLevelItemCount() == 0
    panel.hide_resolved.setChecked(False)
    panel.tree.clearSelection()
    item = first_group(panel).child(0)
    assert item is not None
    item.setSelected(True)
    chosen = item.data(0, COPY_ROLE)
    panel.prefer_copy()
    assert any(r["preferred"] == chosen for r in panel.store.records.values())
    panel.close()
    restored = DuplicateReviewPanel(controller, set)
    qtbot.addWidget(restored)
    assert not restored.local.isChecked()
    assert restored.sort.currentIndex() == 1
    assert len(restored.store.records) == 2
    changed = next(iter(restored.groups.values()))
    restored.store.save([changed], "investigate")
    panel.close()
    assert DuplicateReviewStore(restored.store.path).record(changed) == {
        "fingerprint": changed.fingerprint,
        "state": "investigate",
        "preferred": "",
    }
