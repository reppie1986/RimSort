from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QHeaderView, QTableView, QVBoxLayout, QWidget
from pytestqt.qtbot import QtBot

from app.windows.base_mods_panel import BaseModsPanel, HeaderColumn


class TableHost(QWidget):
    editor_table_view: QTableView
    editor_model: QStandardItemModel

    def setup_columns(self, columns: list[HeaderColumn]) -> None:
        BaseModsPanel._setup_table_and_model(self, columns)  # type: ignore[arg-type]


def test_mod_table_columns_can_be_dragged_without_reset_on_refresh_or_window_resize(
    qtbot: QtBot,
) -> None:
    host = TableHost()
    qtbot.addWidget(host)
    host.setup_columns(["Name", "Replacement", "Path"])
    layout = QVBoxLayout(host)
    layout.addWidget(host.editor_table_view)
    host.resize(900, 300)
    host.show()
    header = host.editor_table_view.horizontalHeader()
    before = header.sectionSize(1)
    edge = QPoint(header.sectionViewportPosition(1) + before - 1, header.height() // 2)
    end = edge + QPoint(100, 0)
    QTest.mousePress(header.viewport(), Qt.MouseButton.LeftButton, pos=edge)
    QTest.mouseMove(header.viewport(), end)
    QTest.mouseRelease(header.viewport(), Qt.MouseButton.LeftButton, pos=end)
    resized = header.sectionSize(1)
    assert resized > before
    host.editor_model.appendRow([QStandardItem(""), QStandardItem("A long mod name")])
    host.editor_model.removeRows(0, host.editor_model.rowCount())
    host.resize(1200, 400)
    qtbot.wait(10)
    assert header.sectionSize(1) == resized
    assert header.sectionResizeMode(0) == QHeaderView.ResizeMode.ResizeToContents


def test_explicit_column_resize_mode_is_preserved(qtbot: QtBot) -> None:
    host = TableHost()
    qtbot.addWidget(host)
    host.setup_columns([("Name", QHeaderView.ResizeMode.ResizeToContents), "Path"])
    header = host.editor_table_view.horizontalHeader()
    assert header.sectionResizeMode(1) == QHeaderView.ResizeMode.ResizeToContents
    assert header.sectionResizeMode(2) == QHeaderView.ResizeMode.Interactive
