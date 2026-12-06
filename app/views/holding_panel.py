"""Storage-only Holding catalogue and background transfer controls."""

from __future__ import annotations

import copy
import hashlib
import re
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

import psutil
from PySide6.QtCore import QCoreApplication, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QShowEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.controllers.metadata_controller import MetadataController
from app.models.metadata.metadata_factory import create_listed_mod_from_path
from app.services.holding_jobs import (
    HoldingCheck,
    HoldingRecord,
    HoldingWorker,
    read_batches,
)
from app.services.holding_transfer import (
    HoldingItem,
    canonical,
    validate_destination,
    validate_source,
)
from app.utils.app_info import AppInfo
from app.utils.event_bus import EventBus

translate = QCoreApplication.translate
HoldingRow = tuple[str, str, str, str, str, HoldingRecord | None]


def game_running() -> bool:
    for process in psutil.process_iter(["name"]):
        try:
            if str(process.info["name"] or "").casefold().startswith("rimworld"):
                return True
        except psutil.NoSuchProcess, psutil.AccessDenied:
            continue
    return False


class HoldingPanel(QWidget):
    busy_changed = Signal(bool)

    def __init__(
        self,
        metadata: MetadataController,
        active: Callable[[], set[str]],
        acquire_steam: Callable[[], bool],
        release_steam: Callable[[], None],
    ) -> None:
        super().__init__()
        self.metadata, self.active = metadata, active
        self.acquire_steam, self.release_steam = acquire_steam, release_steam
        self.settings = metadata.settings
        self.worker: HoldingWorker | None = None
        self._batch_instance = ""
        self._after_stop: Callable[[], None] | None = None
        self._steam_locked = False
        self._catalog: dict[str, tuple[str, str, str]] = {}
        layout = QVBoxLayout(self)
        layout.addWidget(
            QLabel(
                translate(
                    "HoldingPanel",
                    "Holding is storage only. These copies are excluded from normal mod lists, activation and dependency resolution.",
                )
            )
        )
        paths = QHBoxLayout()
        self.folder = QLineEdit(self.default_folder())
        self.browse = QPushButton(translate("HoldingPanel", "Choose Holding folder"))
        self.browse.clicked.connect(self.choose_folder)
        paths.addWidget(self.folder, 1)
        paths.addWidget(self.browse)
        layout.addLayout(paths)
        buttons = QHBoxLayout()
        refresh = QPushButton(translate("HoldingPanel", "Refresh Holding"))
        refresh.clicked.connect(self.refresh)
        opened = QPushButton(translate("HoldingPanel", "Open selected folder"))
        opened.clicked.connect(self.open_folder)
        self.retry = QPushButton(
            translate("HoldingPanel", "Retry selected unsubscribe")
        )
        self.retry.clicked.connect(self.retry_selected)
        self.cancel = QPushButton(translate("HoldingPanel", "Cancel pending work"))
        self.cancel.setEnabled(False)
        self.cancel.clicked.connect(self.cancel_pending)
        for button in (refresh, opened, self.retry, self.cancel):
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self.table = QTreeWidget()
        self.table.setColumnCount(5)
        self.table.setHeaderLabels(
            [
                translate("HoldingPanel", "Mod"),
                translate("HoldingPanel", "Declared versions"),
                translate("HoldingPanel", "Status"),
                translate("HoldingPanel", "Original source"),
                translate("HoldingPanel", "Holding copy"),
            ]
        )
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setDragEnabled(False)
        self.table.setAcceptDrops(False)
        self.table.setSortingEnabled(True)
        self.table.setColumnWidth(0, 260)
        self.table.setColumnWidth(2, 240)
        layout.addWidget(self.table, 1)
        self.details = QPlainTextEdit()
        self.details.setObjectName("RunnerPanelText")
        self.details.setReadOnly(True)
        self.details.setMaximumHeight(125)
        self.table.itemSelectionChanged.connect(self.show_details)
        layout.addWidget(self.details)
        self.status = QLabel(translate("HoldingPanel", "No Holding batch is running."))
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.hide()
        layout.addWidget(self.status)
        layout.addWidget(self.bar)
        self.refresh_timer = QTimer(self)
        self.refresh_timer.setSingleShot(True)
        self.refresh_timer.setInterval(500)
        self.refresh_timer.timeout.connect(self.refresh)

    def default_folder(self) -> str:
        configured = self.settings.holding_folder
        if configured:
            return configured
        workshop = self.settings.instances[
            self.settings.current_instance
        ].workshop_folder
        return (
            str(Path(workshop).parent / "Rimworld Holding")
            if workshop
            else str(AppInfo().app_storage_folder / "Holding")
        )

    def journals(self) -> Path:
        instance = self.settings.instances[self.settings.current_instance]
        identity = f"{self.settings.current_instance}\n{instance.game_folder}\n{instance.local_folder}\n{instance.workshop_folder}"
        key = hashlib.sha256(identity.encode()).hexdigest()[:24]
        return AppInfo().app_storage_folder / "holding" / key

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if not self.busy():
            self.folder.setText(self.default_folder())
        self.refresh()

    def busy(self) -> bool:
        return self.worker is not None

    def choose_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(
            self, translate("HoldingPanel", "Choose Holding folder"), self.folder.text()
        )
        if path:
            self.folder.setText(path)
            self.settings.holding_folder = path
            self.settings.save()
            self.refresh()

    @staticmethod
    def statuses() -> dict[str, str]:
        return {
            "queued": translate("HoldingPanel", "Queued / interrupted"),
            "copying": translate("HoldingPanel", "Copying / interrupted"),
            "verified": translate("HoldingPanel", "Copy verified; original retained"),
            "moved": translate("HoldingPanel", "Local copy moved"),
            "unsubscribe_pending": translate(
                "HoldingPanel", "Unsubscribe pending / interrupted"
            ),
            "unsubscribe_requested": translate(
                "HoldingPanel", "Unsubscribe requested / interrupted"
            ),
            "unsubscribed": translate(
                "HoldingPanel", "Steam subscription absent; copy retained"
            ),
            "unsubscribe_unknown": translate(
                "HoldingPanel", "Unsubscribe unconfirmed; copy retained"
            ),
            "cleanup_pending": translate(
                "HoldingPanel", "Unsubscribed; original cleanup pending"
            ),
            "interrupted": translate("HoldingPanel", "Interrupted; inspect details"),
            "failed": translate("HoldingPanel", "Failed; inspect details"),
        }

    def refresh(self) -> None:
        try:
            root = canonical(self.folder.text())
            records = read_batches(self.journals())
            by_folder = {
                canonical(r.retained): r
                for r in records
                if r.retained and canonical(r.retained).parent == root
            }
            rows: list[HoldingRow] = []
            known: set[Path] = set()
            if root.is_dir():
                instance = self.settings.instances[self.settings.current_instance]
                for path in sorted(root.iterdir(), key=lambda p: p.name.casefold()):
                    if (
                        path.name.startswith(".")
                        or not path.is_dir()
                        or path.is_symlink()
                        or path.is_junction()
                    ):
                        continue
                    record = by_folder.get(path.resolve())
                    if record:
                        known.add(path.resolve())
                        rows.append(self._record_row(record, path))
                    else:
                        key = str(path)
                        if key not in self._catalog:
                            _, mod = create_listed_mod_from_path(
                                path,
                                ".".join(self.metadata.game_version.split(".")[:2]),
                                root,
                                Path(instance.game_folder),
                                None,
                            )
                            self._catalog[key] = (
                                mod.name,
                                ", ".join(sorted(mod.supported_versions)),
                                mod.description,
                            )
                        name, versions, _ = self._catalog[key]
                        rows.append(
                            (
                                name,
                                versions,
                                translate(
                                    "HoldingPanel",
                                    "Existing Holding folder; no transfer record",
                                ),
                                "",
                                key,
                                None,
                            )
                        )
            for path, record in by_folder.items():
                if path not in known:
                    rows.append(self._record_row(record, path))
            self.table.clear()
            for name, versions, state, source, retained, record in rows:
                row = QTreeWidgetItem([name, versions, state, source, retained])
                row.setData(0, Qt.ItemDataRole.UserRole, record)
                for column in range(5):
                    row.setToolTip(column, row.text(column))
                self.table.addTopLevelItem(row)
        except Exception as exc:
            self.status.setText(
                translate("HoldingPanel", "Holding could not be read: {0}").format(
                    str(exc)
                )
            )

    def _record_row(self, record: HoldingRecord, path: Path) -> HoldingRow:
        return (
            record.item.name,
            ", ".join(record.item.versions),
            self.statuses().get(record.state, record.state),
            record.item.source,
            str(path),
            record,
        )

    def show_details(self) -> None:
        selected = self.table.selectedItems()
        record = (
            selected[0].data(0, Qt.ItemDataRole.UserRole)
            if len(selected) == 1
            else None
        )
        if isinstance(record, HoldingRecord):
            self.details.setPlainText(
                translate(
                    "HoldingPanel",
                    "Workshop ID: {0}\nRecovery path: {1}\nDetails: {2}\nUnconfirmed, changed or locked originals are kept.",
                ).format(record.item.workshop_id, record.recovery, record.detail)
            )
        else:
            self.details.clear()

    def open_folder(self) -> None:
        rows = self.table.selectedItems()
        path = Path(rows[0].text(4)) if len(rows) == 1 else Path(self.folder.text())
        if path.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve())))

    def _validate(self, items: tuple[HoldingItem, ...]) -> None:
        if self.busy() and self.settings.current_instance != self._batch_instance:
            raise ValueError("Instance changed during Holding transfer")
        if game_running():
            raise ValueError("Close RimWorld before transferring mods")
        instance = self.settings.instances[self.settings.current_instance]
        validate_destination(
            self.folder.text(), [instance.local_folder, instance.workshop_folder]
        )
        active = {canonical(path) for path in self.active()}
        for item in items:
            source = canonical(item.source)
            expected = (
                instance.workshop_folder if item.workshop else instance.local_folder
            )
            if not expected or source.parent != canonical(expected):
                raise ValueError("A source no longer belongs to this instance")
            if source in active:
                raise ValueError("An active copy cannot be transferred")
            if item.workshop and (
                not re.fullmatch(r"[1-9][0-9]{0,19}", item.workshop_id)
                or int(item.workshop_id) >= 2**64
                or source.name != item.workshop_id
            ):
                raise ValueError("Invalid Workshop identity")
            if source.exists():
                validate_source(item, instance.local_folder, instance.workshop_folder)
            elif not item.workshop:
                raise ValueError("Local source is missing")

    def check_worker(self, request: HoldingCheck) -> None:
        try:
            self._validate(request.items)
        except Exception as exc:
            request.error = str(exc)
        finally:
            request.ready.set()

    def enqueue(self, paths: list[str]) -> None:
        try:
            if self.busy():
                raise ValueError("A Holding batch is already running")
            instance = self.settings.instances[self.settings.current_instance]
            root = validate_destination(
                self.folder.text(), [instance.local_folder, instance.workshop_folder]
            )
            records = []
            for path in dict.fromkeys(paths):
                mod = self.metadata.get_mod(path)
                if mod is None or mod.mod_path is None:
                    raise ValueError("Selected mod metadata is no longer available")
                source = Path(mod.mod_path).absolute()
                workshop = bool(
                    instance.workshop_folder
                    and source.parent == canonical(instance.workshop_folder)
                )
                item = HoldingItem(
                    str(source),
                    mod.name,
                    str(getattr(mod, "package_id", "")),
                    source.name if workshop else "",
                    workshop,
                    tuple(sorted(mod.supported_versions)),
                )
                name = (
                    re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", mod.name).strip(" .")[:80]
                    or "Mod"
                )
                destination = root / f"{name} [{source.name}] {uuid4().hex[:8]}"
                records.append(HoldingRecord(item, retained=str(destination)))
            self._start(records)
        except Exception as exc:
            QMessageBox.warning(
                self,
                translate("HoldingPanel", "Holding transfer could not start"),
                str(exc),
            )

    def retry_selected(self) -> None:
        records = []
        for row in self.table.selectedItems():
            record = row.data(0, Qt.ItemDataRole.UserRole)
            if (
                isinstance(record, HoldingRecord)
                and record.item.workshop
                and record.verified
            ):
                cloned = copy.deepcopy(record)
                cloned.state, cloned.detail = "queued", ""
                records.append(cloned)
        try:
            self._start(records)
        except Exception as exc:
            QMessageBox.warning(
                self,
                translate("HoldingPanel", "Holding transfer could not start"),
                str(exc),
            )

    def _start(self, records: list[HoldingRecord]) -> None:
        if not records:
            return
        if self.busy():
            raise ValueError("A Holding batch is already running")
        self._validate(tuple(r.item for r in records))
        preview = "\n\n".join(
            f"{r.item.name}\n{r.item.source}\n→ {r.retained}" for r in records
        )
        box = QMessageBox(self)
        box.setWindowTitle(
            translate("HoldingPanel", "Preserve selected mods in Holding")
        )
        box.setText(
            translate(
                "HoldingPanel",
                "Preserve {0} selected copies? Workshop copies will be verified before unsubscribe; local originals will be removed only after verification.",
            ).format(len(records))
        )
        box.setInformativeText(
            translate(
                "HoldingPanel",
                "Review the exact sources and destinations in Show Details. Holding copies stay outside the normal mod list. Verified Workshop originals will be removed after unsubscribe is confirmed.",
            )
        )
        box.setDetailedText(preview)
        box.setStandardButtons(
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        box.setDefaultButton(QMessageBox.StandardButton.No)
        if box.exec() != QMessageBox.StandardButton.Yes:
            return
        if any(r.item.workshop for r in records):
            if not self.settings.instances[
                self.settings.current_instance
            ].steam_client_integration:
                raise ValueError(
                    "Steam client integration must be enabled for unsubscribe"
                )
            if not self.acquire_steam():
                raise ValueError("Steam is busy with another operation")
            self._steam_locked = True
        try:
            self._launch(records)
        except Exception:
            if self._steam_locked:
                self.release_steam()
                self._steam_locked = False
            worker, self.worker = self.worker, None
            if worker:
                worker.deleteLater()
            self._set_busy_controls(False)
            raise

    def _launch(self, records: list[HoldingRecord]) -> None:
        self.settings.holding_folder = self.folder.text()
        self.settings.save()
        instance = self.settings.instances[self.settings.current_instance]
        self._batch_instance = self.settings.current_instance
        self.worker = HoldingWorker(
            records,
            self.folder.text(),
            instance.local_folder,
            instance.workshop_folder,
            self.journals(),
            str(AppInfo().libs_folder),
        )
        self.worker.check.connect(self.check_worker)
        self.worker.changed.connect(lambda: self.refresh_timer.start())
        self.worker.progress.connect(
            lambda name, state: self.status.setText(
                translate("HoldingPanel", "{0}: {1}").format(
                    name, self.statuses().get(state, state)
                )
            )
        )
        self.worker.failed.connect(
            lambda error: self.status.setText(
                translate("HoldingPanel", "Batch stopped: {0}").format(error)
            )
        )
        self.worker.finished.connect(self.finished)
        self._set_busy_controls(True)
        self.worker.start()

    def _set_busy_controls(self, busy: bool) -> None:
        for control in (self.folder, self.browse, self.retry):
            control.setEnabled(not busy)
        self.cancel.setEnabled(busy)
        self.bar.setVisible(busy)
        self.busy_changed.emit(busy)

    def cancel_pending(self) -> None:
        if self.worker:
            self.worker.requestInterruption()
            self.status.setText(
                translate(
                    "HoldingPanel",
                    "Stopping pending work. Submitted Steam requests may still complete; retained copies are kept.",
                )
            )

    def finish_then(self, callback: Callable[[], None]) -> None:
        self._after_stop = callback
        self.cancel_pending()

    def finished(self) -> None:
        worker, self.worker = self.worker, None
        if worker:
            worker.deleteLater()
        if self._steam_locked:
            self.release_steam()
            self._steam_locked = False
        self._set_busy_controls(False)
        self.refresh()
        EventBus().do_refresh_mods_lists.emit()
        if self._after_stop:
            callback, self._after_stop = self._after_stop, None
            QTimer.singleShot(0, callback)
