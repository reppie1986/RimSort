from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import Qt
from pytestqt.qtbot import QtBot

from app.controllers.metadata_controller import MetadataController
from app.controllers.mods_panel_controller import ModsPanelController
from app.models.metadata.metadata_structure import (
    AboutXmlMod,
    CaseInsensitiveStr,
    ModType,
)
from app.models.settings import Settings
from app.sort.mod_sorting import ModsPanelSortKey
from app.utils.event_bus import EventBus
from app.views.mods_panel import ModsPanel


@pytest.fixture
def search_panel(
    qtbot: QtBot,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fresh_event_bus: None,
) -> ModsPanel:
    settings = Settings()
    settings.include_mod_notes_in_mod_name_filter = False
    settings.save_inactive_mods_sort_state = False
    mods = {}
    for key, name, package_id, author, source in [
        ("alpha", "Needle Alpha", "example.alpha", "Someone", ModType.LOCAL),
        ("beta", "Beta", "needle.beta", "Needle Author", ModType.LOCAL),
        ("gamma", "Needle Gamma", "example.gamma", "Other", ModType.STEAM_WORKSHOP),
    ]:
        path = tmp_path / key
        path.mkdir()
        mods[str(path)] = AboutXmlMod(
            name=name,
            package_id=CaseInsensitiveStr(package_id),
            authors=[author],
            _mod_path=path,
            _mod_type=source,
        )
    metadata = MagicMock()
    metadata.mods_metadata = mods
    metadata.get_mod.side_effect = mods.get
    metadata.is_version_mismatch.return_value = False
    metadata.has_alternative_mod.return_value = None
    metadata.game_version = "1.6"
    monkeypatch.setattr(MetadataController, "instance", lambda: metadata)
    panel = ModsPanel(settings, metadata)
    qtbot.addWidget(panel)
    for mod_list in [panel.active_mods_list, panel.inactive_mods_list]:
        mod_list.recreate_mod_list(mod_list.list_type, list(mods), filtering=True)
    return panel


def _assert_matches(
    panel: ModsPanel, list_type: str, matches: set[str], hide: bool
) -> None:
    mod_list = (
        panel.active_mods_list if list_type == "Active" else panel.inactive_mods_list
    )
    actual = set()
    for index in range(mod_list.count()):
        item = mod_list.item(index)
        data = item.data(Qt.ItemDataRole.UserRole)
        name = Path(data.path).name
        assert item.isHidden() == (hide and name not in matches)
        assert data.filtered == (not hide and name not in matches)
        assert data.hidden_by_filter == (hide and name not in matches)
        if not item.isHidden() and not data.filtered:
            actual.add(name)
    assert actual == matches
    label = (
        panel.active_mods_label if list_type == "Active" else panel.inactive_mods_label
    )
    expected_count = f"[{len(matches)}/3]" if len(matches) < 3 else "[3]"
    assert label.text() == f"{list_type} {expected_count}"


def _sort_inactive(panel: ModsPanel, qtbot: QtBot, action: str) -> None:
    if action == "direction":
        panel.inactive_mods_sort_order_button.click()
        qtbot.waitUntil(lambda: panel._pending_sort_params is None)
    elif action == "key":
        panel.inactive_mods_sort_combobox.setCurrentIndex(
            panel.inactive_mods_sort_combobox.findData(ModsPanelSortKey.PACKAGEID)
        )
        qtbot.waitUntil(lambda: panel._pending_sort_params is None)
    else:
        # Supply a completed worker result deterministically; use the real rebuild.
        paths = panel.inactive_mods_list.paths.copy()
        panel._size_current_uuids = paths
        panel._on_folder_size_finished(
            {
                path: {"alpha": 30, "beta": 10, "gamma": 20}[Path(path).name]
                for path in paths
            }
        )


def _duplicate_pair(panel: ModsPanel) -> None:
    metadata = panel.metadata_controller
    assert isinstance(metadata, MagicMock)
    mods = list(metadata.mods_metadata.values())
    mods[2].package_id = mods[0].package_id
    metadata.packageid_to_paths = {
        str(mods[0].package_id): {mods[0].uuid, mods[2].uuid},
        str(mods[1].package_id): {mods[1].uuid},
    }


def _visible_inactive(panel: ModsPanel) -> set[str]:
    mod_list = panel.inactive_mods_list
    return {
        Path(mod_list.paths[row]).name
        for row in range(mod_list.count())
        if not mod_list.item(row).isHidden()
    }


@pytest.mark.parametrize("highlight_search", [False, True])
def test_duplicates_toggle_filters_existing_list_without_search(
    search_panel: ModsPanel, highlight_search: bool
) -> None:
    panel = search_panel
    _duplicate_pair(panel)
    if highlight_search:
        panel.on_inactive_mods_mode_filter_toggle()
    panel.inactive_mods_list.item(0).setSelected(True)
    panel.inactive_mods_list.item(1).setSelected(True)
    paths = panel.inactive_mods_list.paths.copy()
    panel.inactive_duplicates_only_button.click()
    assert panel.inactive_mods_search.text() == ""
    assert _visible_inactive(panel) == {"alpha", "gamma"}
    assert panel.inactive_mods_list.paths == paths
    assert panel.inactive_mods_list.item(0).isSelected()
    assert not panel.inactive_mods_list.item(1).isSelected()
    assert panel.inactive_mods_label.text() == "Inactive [2/3]"
    assert all(
        not panel.active_mods_list.item(row).isHidden()
        for row in range(panel.active_mods_list.count())
    )
    panel.inactive_duplicates_only_button.click()
    assert _visible_inactive(panel) == {"alpha", "beta", "gamma"}


@pytest.mark.parametrize("sort_action", ["direction", "key", "folder_size"])
def test_duplicates_toggle_combines_with_existing_filters_and_survives_sort(
    search_panel: ModsPanel, qtbot: QtBot, sort_action: str
) -> None:
    panel = search_panel
    _duplicate_pair(panel)
    panel.inactive_duplicates_only_button.click()
    panel.inactive_mods_search.setText("gamma")
    assert _visible_inactive(panel) == {"gamma"}
    panel.inactive_mods_search.clear()
    filters = panel.inactive_filter_button.filter_panel
    for source, checkbox in filters._source_checkboxes.items():
        checkbox.setChecked(source == "local")
    assert _visible_inactive(panel) == {"alpha"}
    _sort_inactive(panel, qtbot, sort_action)
    assert _visible_inactive(panel) == {"alpha"}
    assert panel.inactive_duplicates_only_button.isChecked()
    panel.reset_all_filters_and_search("Inactive")
    assert not panel.inactive_duplicates_only_button.isChecked()
    assert _visible_inactive(panel) == {"alpha", "beta", "gamma"}


def test_duplicates_toggle_rechecks_identity_map_after_refresh(
    search_panel: ModsPanel,
) -> None:
    panel = search_panel
    _duplicate_pair(panel)
    panel.inactive_duplicates_only_button.click()
    assert _visible_inactive(panel) == {"alpha", "gamma"}
    metadata = panel.metadata_controller
    assert isinstance(metadata, MagicMock)
    metadata.packageid_to_paths = {
        str(mod.package_id): {mod.uuid} for mod in metadata.mods_metadata.values()
    }
    panel._apply_search_and_filters("Inactive", "")
    assert _visible_inactive(panel) == set()


@pytest.mark.parametrize("sort_action", ["direction", "key", "folder_size"])
@pytest.mark.parametrize("highlight", [False, True])
def test_version_toggle_uses_existing_checks_combines_and_survives_sort(
    search_panel: ModsPanel, qtbot: QtBot, sort_action: str, highlight: bool
) -> None:
    panel = search_panel
    metadata = panel.metadata_controller
    assert isinstance(metadata, MagicMock)
    metadata.game_version = "1.7.5028"
    metadata.metadata_mediator.no_version_warning = {}
    for path, mod in metadata.mods_metadata.items():
        mod.supported_versions = {"1.7" if Path(path).name == "beta" else "1.6"}
    metadata.is_version_mismatch.side_effect = lambda path: (
        MetadataController.is_version_mismatch(metadata, path)
    )
    if highlight:
        panel.on_inactive_mods_mode_filter_toggle()
    original_active = panel.active_mods_list.paths.copy()
    panel.inactive_mods_list.item(1).setSelected(True)
    panel.inactive_version_mismatch_button.click()
    assert _visible_inactive(panel) == {"alpha", "gamma"}
    assert not panel.inactive_mods_list.item(1).isSelected()
    assert panel.inactive_mods_label.text() == "Inactive [2/3]"
    _sort_inactive(panel, qtbot, sort_action)
    assert _visible_inactive(panel) == {"alpha", "gamma"}
    assert panel.inactive_version_mismatch_button.isChecked()
    _duplicate_pair(panel)
    panel.inactive_duplicates_only_button.click()
    assert _visible_inactive(panel) == {"alpha", "gamma"}
    if not highlight:
        panel.inactive_mods_search.setText("gamma")
        assert _visible_inactive(panel) == {"gamma"}
        panel.inactive_mods_search.clear()
    metadata.metadata_mediator.no_version_warning = {"example.alpha": True}
    panel._apply_search_and_filters("Inactive", "")
    assert _visible_inactive(panel) == set()  # Both copies have the exempted ID.
    assert panel.active_mods_list.paths == original_active
    assert all(
        not panel.active_mods_list.item(row).isHidden()
        for row in range(panel.active_mods_list.count())
    )
    panel.reset_all_filters_and_search("Inactive")
    assert not panel.inactive_version_mismatch_button.isChecked()
    assert _visible_inactive(panel) == {"alpha", "beta", "gamma"}


def test_holding_action_only_emits_visible_selected_inactive_copies(
    search_panel: ModsPanel, qtbot: QtBot
) -> None:
    panel = search_panel
    panel.inactive_mods_list.selectAll()
    hidden = panel.inactive_mods_list.item(1)
    hidden.setHidden(True)
    with qtbot.waitSignal(EventBus().do_preserve_to_holding) as signal:
        panel.inactive_mods_list.preserve_selected_in_holding()
    assert signal.args is not None
    assert {Path(path).name for path in signal.args[0]} == {"alpha", "gamma"}
    with qtbot.assertNotEmitted(EventBus().do_preserve_to_holding):
        panel.active_mods_list.preserve_selected_in_holding()


@pytest.mark.parametrize("list_type", ["Active", "Inactive"])
@pytest.mark.parametrize("field", ["PackageId", "Author(s)"])
@pytest.mark.parametrize("hide", [True, False])
def test_field_change_reapplies_current_query(
    search_panel: ModsPanel, list_type: str, field: str, hide: bool
) -> None:
    panel = search_panel
    if not hide:
        panel.signal_search_mode_filter(list_type)
    search = (
        panel.active_mods_search
        if list_type == "Active"
        else panel.inactive_mods_search
    )
    selector = (
        panel.active_mods_search_filter
        if list_type == "Active"
        else panel.inactive_mods_search_filter
    )
    search.setText("needle")
    _assert_matches(panel, list_type, {"alpha", "gamma"}, hide)

    selector.setCurrentText(panel.tr(field))
    _assert_matches(panel, list_type, {"beta"}, hide)
    assert search.text() == "needle"

    selector.setCurrentText(panel.tr("Name"))
    _assert_matches(panel, list_type, {"alpha", "gamma"}, hide)
    search.clear()
    _assert_matches(panel, list_type, {"alpha", "beta", "gamma"}, hide)


@pytest.mark.parametrize("hide", [True, False])
@pytest.mark.parametrize("filter_kind", ["query", "source", "both", "none"])
@pytest.mark.parametrize("sort_action", ["direction", "key", "folder_size"])
def test_inactive_sort_preserves_current_filters(
    search_panel: ModsPanel,
    qtbot: QtBot,
    hide: bool,
    filter_kind: str,
    sort_action: str,
) -> None:
    panel = search_panel
    panel.inactive_mods_sort_combobox.setCurrentIndex(
        panel.inactive_mods_sort_combobox.findData(ModsPanelSortKey.MODNAME)
    )
    qtbot.waitUntil(lambda: panel._pending_sort_params is None)
    if not hide:
        panel.on_inactive_mods_mode_filter_toggle()
    if filter_kind in ("source", "both"):
        filter_panel = panel.inactive_filter_button.filter_panel
        for source, checkbox in filter_panel._source_checkboxes.items():
            checkbox.setChecked(source == "local")
    if filter_kind in ("query", "both"):
        panel.inactive_mods_search.setText("needle")
    expected = {
        "query": {"alpha", "gamma"},
        "source": {"alpha", "beta"},
        "both": {"alpha"},
        "none": {"alpha", "beta", "gamma"},
    }[filter_kind]
    _assert_matches(panel, "Inactive", expected, hide)
    paths = panel.inactive_mods_list.paths.copy()

    _sort_inactive(panel, qtbot, sort_action)

    _assert_matches(panel, "Inactive", expected, hide)
    assert set(panel.inactive_mods_list.paths) == set(paths)
    assert panel.inactive_mods_search.text() == (
        "needle" if filter_kind in ("query", "both") else ""
    )
    if sort_action == "direction":
        ordered = ["beta", "alpha", "gamma"]
    elif sort_action == "key":
        ordered = ["beta", "gamma", "alpha"]
    else:
        ordered = ["alpha", "gamma", "beta"]
    assert [Path(path).name for path in panel.inactive_mods_list.paths] == ordered


@pytest.mark.parametrize("summary", ["warnings", "errors", "new", "updated"])
@pytest.mark.parametrize("sort_action", ["direction", "key", "folder_size"])
def test_inactive_sort_preserves_active_summary_filter(
    search_panel: ModsPanel, qtbot: QtBot, summary: str, sort_action: str
) -> None:
    panel = search_panel
    panel.settings.show_save_comparison_indicators = True
    panel.settings.mod_list_updated_indicator = True
    panel.inactive_mods_search.setText("needle")
    controller = ModsPanelController(panel, panel.settings)
    active_list = panel.active_mods_list
    for index in range(active_list.count()):
        item = active_list.item(index)
        data = item.data(Qt.ItemDataRole.UserRole)
        matches = Path(data.path).name == "alpha"
        data.warnings = "warning" if matches else ""
        data.errors = "error" if matches else ""
        data.__dict__["is_new"] = matches
        data.__dict__["is_recently_updated"] = matches
        item.setData(Qt.ItemDataRole.UserRole, data)
    label = {
        "warnings": panel.warnings_text,
        "errors": panel.errors_text,
        "new": panel.new_text,
        "updated": panel.updated_text,
    }[summary]
    flag = "news_label_active" if summary == "new" else f"{summary}_label_active"
    label.clicked.emit()
    assert getattr(controller, flag)
    before = [
        active_list.item(index).isHidden() for index in range(active_list.count())
    ]
    assert before == [False, True, True]

    _sort_inactive(panel, qtbot, sort_action)

    assert getattr(controller, flag)
    assert [
        active_list.item(index).isHidden() for index in range(active_list.count())
    ] == before
    _assert_matches(panel, "Inactive", {"alpha", "gamma"}, True)
