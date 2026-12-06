"""Background verified preservation and a durable batch journal."""

from __future__ import annotations

import json
import multiprocessing
from dataclasses import asdict, dataclass, field
from pathlib import Path
from queue import Empty
from threading import Event
from time import monotonic
from uuid import uuid4

from PySide6.QtCore import QThread, Signal

from app.services.holding_transfer import (
    HoldingItem,
    Manifest,
    preserve,
    remove_local_original,
    remove_verified_original,
    tree_manifest,
    validate_destination,
)
from app.utils.json_utils import atomic_json_dump
from app.utils.steam.holding_unsubscribe import unsubscribe_preserved


@dataclass
class HoldingRecord:
    item: HoldingItem
    retained: str = ""
    manifest: Manifest = field(default_factory=dict)
    state: str = "queued"
    detail: str = ""
    recovery: str = ""
    account: str = ""
    verified: bool = False


@dataclass
class HoldingCheck:
    items: tuple[HoldingItem, ...]
    ready: Event = field(default_factory=Event)
    error: str = ""


def read_batches(directory: Path) -> list[HoldingRecord]:
    result: list[HoldingRecord] = []
    if not directory.is_dir():
        return result
    for path in sorted(
        directory.glob("*.json"), key=lambda entry: entry.stat().st_mtime_ns
    ):
        if path.name.startswith("tmp"):
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("version") != 1:
            raise ValueError(f"Unsupported Holding journal: {path.name}")
        for raw in data.get("records", []):
            item = HoldingItem(**raw["item"])
            if not isinstance(item.workshop, bool) or not all(
                isinstance(value, str)
                for value in (item.source, item.name, item.package_id, item.workshop_id)
            ):
                raise ValueError("Invalid Holding item identity")
            if not isinstance(item.versions, (list, tuple)) or not all(
                isinstance(version, str) for version in item.versions
            ):
                raise ValueError("Invalid Holding version metadata")
            manifest = {
                key: (value[0], value[1])
                for key, value in raw.get("manifest", {}).items()
            }
            if not all(
                isinstance(key, str)
                and isinstance(size, int)
                and isinstance(digest, str)
                and ((size == -1 and digest == "") or (size >= 0 and len(digest) == 64))
                for key, (size, digest) in manifest.items()
            ) or not all(
                isinstance(raw.get(key, ""), str)
                for key in ("retained", "state", "detail", "recovery", "account")
            ):
                raise ValueError("Invalid Holding journal record")
            result.append(
                HoldingRecord(
                    item=item,
                    retained=raw.get("retained", ""),
                    manifest=manifest,
                    state=raw.get("state", "unknown"),
                    detail=raw.get("detail", ""),
                    recovery=raw.get("recovery", ""),
                    account=raw.get("account", ""),
                    verified=raw.get("verified", False) is True,
                )
            )
    return result


class HoldingWorker(QThread):
    changed = Signal()
    progress = Signal(str, str)
    check = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        records: list[HoldingRecord],
        target: str,
        local: str,
        workshop: str,
        journals: Path,
        libs: str,
    ) -> None:
        super().__init__()
        self.records = records
        self.target, self.local, self.workshop = target, local, workshop
        self.journal = journals / (uuid4().hex + ".json")
        self.libs = libs

    def _save(self) -> None:
        self.journal.parent.mkdir(parents=True, exist_ok=True)
        atomic_json_dump(
            {"version": 1, "records": [asdict(record) for record in self.records]},
            str(self.journal),
            indent=2,
        )
        self.changed.emit()

    def _guard(self, items: tuple[HoldingItem, ...]) -> None:
        request = HoldingCheck(items)
        self.check.emit(request)
        deadline = monotonic() + 15
        while not request.ready.wait(0.1):
            if self.isInterruptionRequested() or monotonic() > deadline:
                raise InterruptedError("Holding preflight was cancelled or timed out")
        if request.error:
            raise ValueError(request.error)
        if self.isInterruptionRequested():
            raise InterruptedError("Holding transfer cancelled")

    def _state(self, record: HoldingRecord, state: str) -> None:
        record.state = state
        self._save()
        self.progress.emit(record.item.name, state)

    def run(self) -> None:
        try:
            self._save()
            target = validate_destination(self.target, [self.local, self.workshop])
            for record in self.records:
                if self.isInterruptionRequested():
                    break
                try:
                    self._guard((record.item,))
                    if record.verified:
                        retained = Path(record.retained)
                        if retained.parent.resolve() != target:
                            raise ValueError(
                                "Retained copy is outside this Holding directory"
                            )
                        if (
                            tree_manifest(retained, self.isInterruptionRequested)
                            != record.manifest
                        ):
                            raise ValueError("Retained copy failed verification")
                    else:
                        self._state(record, "copying")
                        retained, manifest = preserve(
                            record.item,
                            target,
                            self.local,
                            self.workshop,
                            self.isInterruptionRequested,
                            Path(record.retained) if record.retained else None,
                        )
                        record.retained, record.manifest = str(retained), manifest
                        record.verified = True
                    self._state(record, "verified")
                    if not record.item.workshop:
                        self._guard((record.item,))

                        def checkpoint(
                            path: Path, record: HoldingRecord = record
                        ) -> None:
                            record.recovery = str(path)
                            self._save()

                        remove_local_original(
                            record.item,
                            retained,
                            record.manifest,
                            self.local,
                            self.workshop,
                            self.isInterruptionRequested,
                            checkpoint,
                        )
                        record.recovery = ""
                        self._state(record, "moved")
                except Exception as exc:
                    record.detail = f"{type(exc).__name__}: {exc}"
                    self._state(
                        record,
                        "interrupted"
                        if isinstance(exc, InterruptedError)
                        else "failed",
                    )
            pending = [
                r for r in self.records if r.item.workshop and r.state == "verified"
            ]
            if pending and not self.isInterruptionRequested():
                self._guard(tuple(r.item for r in pending))
                for record in pending:
                    if (
                        tree_manifest(
                            Path(record.retained), self.isInterruptionRequested
                        )
                        != record.manifest
                    ):
                        raise ValueError("Retained copy changed before unsubscribe")
                    source = Path(record.item.source)
                    if (
                        source.exists()
                        and tree_manifest(source, self.isInterruptionRequested)
                        != record.manifest
                    ):
                        raise ValueError(
                            "Workshop source changed before unsubscribe; preserve it again"
                        )
                    self._state(record, "unsubscribe_pending")
                self._unsubscribe(pending)
                for record in pending:
                    if record.state != "unsubscribed":
                        continue
                    try:
                        self._guard((record.item,))
                        if Path(record.item.source).exists():

                            def cleanup_checkpoint(
                                path: Path, record: HoldingRecord = record
                            ) -> None:
                                record.recovery = str(path)
                                self._save()

                            remove_verified_original(
                                record.item,
                                Path(record.retained),
                                record.manifest,
                                (self.local, self.workshop),
                                self.isInterruptionRequested,
                                cleanup_checkpoint,
                            )
                        record.recovery = ""
                        self._save()
                    except Exception as exc:
                        record.detail = f"{type(exc).__name__}: {exc}"
                        self._state(record, "cleanup_pending")
            for record in self.records:
                if record.state in {"queued", "copying"}:
                    record.state = "interrupted"
            self._save()
        except Exception as exc:
            self.failed.emit(f"{type(exc).__name__}: {exc}")

    def _unsubscribe(self, pending: list[HoldingRecord]) -> None:
        context = multiprocessing.get_context("spawn")
        events = context.Queue()
        ids = list(dict.fromkeys(r.item.workshop_id for r in pending))
        process = context.Process(
            target=unsubscribe_preserved, args=(ids, self.libs, events)
        )
        deadline = monotonic() + 60 + len(ids) * 10
        try:
            process.start()
            done = False
            while (
                not done
                and monotonic() < deadline
                and not self.isInterruptionRequested()
            ):
                try:
                    message = events.get(timeout=0.1)
                except Empty:
                    if not process.is_alive():
                        break
                    continue
                kind = message["kind"]
                if kind == "done":
                    done = True
                elif kind == "account":
                    for record in pending:
                        record.account = message["account"]
                    self._save()
                elif kind == "error":
                    for record in pending:
                        record.detail = message["detail"]
                    self._save()
                else:
                    for record in pending:
                        if record.item.workshop_id == message.get("id"):
                            state = {
                                "requested": "unsubscribe_requested",
                                "confirmed": "unsubscribed",
                                "unknown": "unsubscribe_unknown",
                            }[kind]
                            self._state(record, state)
            process.join(timeout=1)
        finally:
            if process.is_alive():
                process.terminate()
                process.join(timeout=2)
            events.close()
            events.join_thread()
            for record in pending:
                if record.state in {"unsubscribe_pending", "unsubscribe_requested"}:
                    record.state = "unsubscribe_unknown"
            self._save()
