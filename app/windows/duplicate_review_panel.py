"""Read-only duplicate review using RimSort's existing installed metadata."""

from __future__ import annotations

import hashlib
from collections.abc import Callable

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.controllers.metadata_controller import MetadataController
from app.services.duplicate_review import (
    LOCAL_TYPES,
    DuplicateGroup,
    DuplicateReviewStore,
    collect_groups,
)
from app.utils.app_info import AppInfo

translate = QCoreApplication.translate
GROUP_ROLE = Qt.ItemDataRole.UserRole
COPY_ROLE = Qt.ItemDataRole.UserRole + 1
PRIORITY_ROLE = Qt.ItemDataRole.UserRole + 2


class ReviewItem(QTreeWidgetItem):
    def __lt__(self, other: QTreeWidgetItem) -> bool:
        tree = self.treeWidget()
        column = tree.sortColumn() if tree else 0
        if column == 2:
            return (self.data(2, PRIORITY_ROLE), self.text(0).casefold()) < (
                other.data(2, PRIORITY_ROLE),
                other.text(0).casefold(),
            )
        return self.text(column).casefold() < other.text(column).casefold()


class DuplicateReviewPanel(QWidget):
    def __init__(
        self,
        metadata_controller: MetadataController,
        active_keys: Callable[[], set[str]],
    ) -> None:
        super().__init__()
        self.setObjectName("duplicateModsPanel")
        self.metadata_controller = metadata_controller
        self.active_keys = active_keys
        self.groups: dict[str, DuplicateGroup] = {}
        self._closed = False
        settings = metadata_controller.settings
        instance = settings.instances[settings.current_instance]
        identity = f"{settings.current_instance}\n{instance.game_folder}\n{instance.config_folder}"
        key = hashlib.sha256(identity.encode()).hexdigest()[:24]
        self.store = DuplicateReviewStore(
            AppInfo().app_storage_folder / "duplicate-review" / f"{key}.json"
        )
        self.setWindowTitle(
            translate("DuplicateReviewPanel", "RimSort - Duplicate Review")
        )
        self.resize(1250, 800)
        layout = QVBoxLayout(self)
        layout.addWidget(
            QLabel(
                translate(
                    "DuplicateReviewPanel",
                    "Review choices only. No files, subscriptions, active list or load priorities are changed.",
                )
            )
        )
        controls = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText(
            translate("DuplicateReviewPanel", "Search name, package ID or path")
        )
        controls.addWidget(self.search, 1)
        self.workshop = QCheckBox(translate("DuplicateReviewPanel", "Workshop"))
        self.local = QCheckBox(translate("DuplicateReviewPanel", "Local"))
        self.inactive = QCheckBox(
            translate("DuplicateReviewPanel", "Groups with inactive copies")
        )
        self.hide_resolved = QCheckBox(
            translate("DuplicateReviewPanel", "Hide resolved groups")
        )
        for checkbox in (self.workshop, self.local, self.inactive):
            checkbox.setChecked(True)
        for checkbox in (
            self.workshop,
            self.local,
            self.inactive,
            self.hide_resolved,
        ):
            controls.addWidget(checkbox)
            checkbox.toggled.connect(self.populate)
        self.sort = QComboBox()
        self.sort.addItems(
            [
                translate("DuplicateReviewPanel", "Name A-Z"),
                translate("DuplicateReviewPanel", "Name Z-A"),
                translate("DuplicateReviewPanel", "Priority: investigate first"),
                translate("DuplicateReviewPanel", "Priority: easy first"),
            ]
        )
        controls.addWidget(self.sort)
        layout.addLayout(controls)
        self.summary = QLabel()
        layout.addWidget(self.summary)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(8)
        self.tree.setHeaderLabels(
            [
                translate("DuplicateReviewPanel", "Name"),
                translate("DuplicateReviewPanel", "Grouped because"),
                translate("DuplicateReviewPanel", "Priority"),
                translate("DuplicateReviewPanel", "Source"),
                translate("DuplicateReviewPanel", "Activity"),
                translate("DuplicateReviewPanel", "Declared versions"),
                translate("DuplicateReviewPanel", "Review"),
                translate("DuplicateReviewPanel", "Path"),
            ]
        )
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setSortingEnabled(True)
        self.tree.setColumnWidth(0, 280)
        self.tree.setColumnWidth(1, 260)
        self.tree.setColumnWidth(2, 110)
        self.tree.setColumnWidth(6, 190)
        layout.addWidget(self.tree, 1)
        self.details = QPlainTextEdit()
        self.details.setObjectName("RunnerPanelText")
        self.details.setReadOnly(True)
        self.details.setMaximumHeight(155)
        layout.addWidget(self.details)
        actions = QHBoxLayout()
        prefer = QPushButton(translate("DuplicateReviewPanel", "Prefer this copy"))
        prefer.clicked.connect(self.prefer_copy)
        actions.addWidget(prefer)
        self.state = QComboBox()
        for state, label in self.state_labels().items():
            self.state.addItem(label, state)
        actions.addWidget(self.state)
        apply = QPushButton(
            translate("DuplicateReviewPanel", "Apply review to selected groups")
        )
        apply.clicked.connect(self.save_review)
        actions.addWidget(apply)
        refresh = QPushButton(translate("DuplicateReviewPanel", "Refresh view"))
        refresh.clicked.connect(self.refresh)
        actions.addWidget(refresh)
        layout.addLayout(actions)
        self.search.textChanged.connect(self.populate)
        self.sort.currentIndexChanged.connect(self.sort_changed)
        self.tree.itemSelectionChanged.connect(self.show_details)
        metadata_controller.metadata_refreshed.connect(self.refresh)
        self.workshop.setChecked(bool(self.store.view.get("workshop", True)))
        self.local.setChecked(bool(self.store.view.get("local", True)))
        self.inactive.setChecked(bool(self.store.view.get("inactive", True)))
        self.hide_resolved.setChecked(bool(self.store.view.get("hide_resolved", False)))
        self.sort.setCurrentIndex(int(self.store.view.get("sort", 0)))
        self.refresh()

    @staticmethod
    def state_labels() -> dict[str, str]:
        return {
            "resolved": translate("DuplicateReviewPanel", "Reviewed / resolved"),
            "keep_both": translate("DuplicateReviewPanel", "Keep both"),
            "ignored": translate("DuplicateReviewPanel", "Ignore duplicate for review"),
            "investigate": translate("DuplicateReviewPanel", "Needs investigation"),
        }

    def refresh(self) -> None:
        target = ".".join(self.metadata_controller.game_version.split(".")[:2])
        groups = collect_groups(
            self.metadata_controller.mods_metadata, self.active_keys(), target
        )
        self.groups = {group.key: group for group in groups}
        self.populate()

    def review_label(self, group: DuplicateGroup) -> str:
        record = self.store.record(group)
        if record is None:
            return translate("DuplicateReviewPanel", "Unreviewed / metadata changed")
        if record.get("state") == "preferred":
            copy = next(c for c in group.copies if c.key == record["preferred"])
            return translate("DuplicateReviewPanel", "Preferred: {0}").format(copy.name)
        return self.state_labels().get(record["state"], "")

    def populate(self) -> None:
        selected = {item.data(0, GROUP_ROLE) for item in self.tree.selectedItems()}
        self.tree.setSortingEnabled(False)
        self.tree.clear()
        source_visibility = {
            **{source.value: self.local.isChecked() for source in LOCAL_TYPES},
            "Steam Workshop": self.workshop.isChecked(),
        }
        priorities = {
            "easy": translate("DuplicateReviewPanel", "Easy"),
            "compare": translate("DuplicateReviewPanel", "Compare"),
            "investigate": translate("DuplicateReviewPanel", "Investigate"),
        }
        reasons = {
            "package": translate("DuplicateReviewPanel", "Same package ID"),
            "workshop": translate("DuplicateReviewPanel", "Same Workshop ID"),
        }
        shown = 0
        for group in self.groups.values():
            if self.inactive.isChecked() and all(c.active for c in group.copies):
                continue
            record = self.store.record(group)
            if (
                self.hide_resolved.isChecked()
                and record
                and record["state"] != "investigate"
            ):
                continue
            visible = [c for c in group.copies if source_visibility[c.source]]
            if not visible:
                continue
            query = self.search.text().casefold()
            if query and not any(
                query in f"{c.name} {c.package_id} {c.workshop_id} {c.key}".casefold()
                for c in group.copies
            ):
                continue
            shown += 1
            parent = ReviewItem(
                self.tree,
                [
                    group.copies[0].name,
                    "; ".join(reasons[r] for r in group.reasons),
                    priorities[group.priority],
                    "",
                    "",
                    "",
                    self.review_label(group),
                    "",
                ],
            )
            parent.setData(0, GROUP_ROLE, group.key)
            for column in range(self.tree.columnCount()):
                parent.setToolTip(column, parent.text(column))
            rank = {"easy": 0, "compare": 1, "investigate": 2}[group.priority]
            parent.setData(2, PRIORITY_ROLE, rank)
            parent.setSelected(group.key in selected)
            for copy in visible:
                item = ReviewItem(
                    parent,
                    [
                        copy.name,
                        "",
                        "",
                        copy.source,
                        translate("DuplicateReviewPanel", "Active context")
                        if copy.active
                        else translate("DuplicateReviewPanel", "Inactive"),
                        ", ".join(copy.versions),
                        "",
                        copy.key,
                    ],
                )
                item.setData(0, GROUP_ROLE, group.key)
                item.setData(0, COPY_ROLE, copy.key)
                item.setData(2, PRIORITY_ROLE, rank)
                item.setToolTip(0, copy.name)
                item.setToolTip(7, copy.key)
            hidden = len(group.copies) - len(visible)
            if hidden:
                parent.setText(
                    3,
                    translate(
                        "DuplicateReviewPanel", "{0} hidden matching copies"
                    ).format(hidden),
                )
            parent.setExpanded(True)
        self.tree.setSortingEnabled(True)
        self.sort_changed()
        self.summary.setText(
            translate(
                "DuplicateReviewPanel", "{0} groups shown / {1} known groups"
            ).format(shown, len(self.groups))
        )
        self.show_details()

    def sort_changed(self) -> None:
        index = self.sort.currentIndex()
        self.tree.sortItems(
            0 if index < 2 else 2,
            Qt.SortOrder.AscendingOrder
            if index in (0, 3)
            else Qt.SortOrder.DescendingOrder,
        )

    def show_details(self) -> None:
        items = self.tree.selectedItems()
        if not items:
            self.details.clear()
            return
        group = self.groups[items[0].data(0, GROUP_ROLE)]
        context = translate(
            "DuplicateReviewPanel",
            "Content not compared. Priority is queue ordering, not a compatibility or security verdict.\n"
            "All matching copies, including hidden sources:\n{0}\n"
            "Preferences do not activate copies. Reviews reopen on membership or observed metadata changes; asset contents are not monitored.",
        )
        self.details.setPlainText(
            context.format(
                "\n".join(
                    f"{c.name} [{c.source}] | {c.package_id} | {c.workshop_id}\n{c.key}"
                    for c in group.copies
                )
            )
        )

    def persist(
        self, groups: list[DuplicateGroup], state: str, preferred: str = ""
    ) -> None:
        try:
            self.store.save(groups, state, preferred)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(
                self,
                translate("DuplicateReviewPanel", "Review could not be saved"),
                str(exc),
            )
            return
        self.populate()

    def save_review(self) -> None:
        keys = {item.data(0, GROUP_ROLE) for item in self.tree.selectedItems()}
        if not keys:
            return
        self.persist([self.groups[key] for key in keys], str(self.state.currentData()))

    def prefer_copy(self) -> None:
        selected = self.tree.selectedItems()
        if len(selected) != 1 or not selected[0].data(0, COPY_ROLE):
            self.summary.setText(
                translate("DuplicateReviewPanel", "Select one specific copy to prefer.")
            )
            return
        item = selected[0]
        self.persist(
            [self.groups[item.data(0, GROUP_ROLE)]],
            "preferred",
            str(item.data(0, COPY_ROLE)),
        )

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._closed:
            event.accept()
            return
        self._closed = True
        try:
            self.store.save_view(
                {
                    "workshop": self.workshop.isChecked(),
                    "local": self.local.isChecked(),
                    "inactive": self.inactive.isChecked(),
                    "hide_resolved": self.hide_resolved.isChecked(),
                    "sort": self.sort.currentIndex(),
                }
            )
        except OSError as exc:
            QMessageBox.warning(
                self,
                translate("DuplicateReviewPanel", "View settings could not be saved"),
                str(exc),
            )
        super().closeEvent(event)
