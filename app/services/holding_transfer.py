"""Verified preservation outside the installed mod catalogue."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

Manifest = dict[str, tuple[int, str]]


@dataclass(frozen=True)
class HoldingItem:
    source: str
    name: str
    package_id: str
    workshop_id: str
    workshop: bool
    versions: tuple[str, ...] = ()


def canonical(path: str | Path) -> Path:
    return Path(path).expanduser().resolve()


def validate_source(item: HoldingItem, local: str, workshop: str) -> Path:
    source = Path(item.source)
    plain(source, directory=True)
    expected = workshop if item.workshop else local
    if not expected or canonical(source).parent != canonical(expected):
        raise ValueError("Source is outside the configured mod root")
    if item.workshop and (
        not source.name.isdecimal() or source.name != item.workshop_id
    ):
        raise ValueError("Workshop ID does not match the source directory")
    return canonical(source)


def validate_destination(destination: str | Path, roots: list[str]) -> Path:
    target = canonical(destination)
    if target == Path(target.anchor):
        raise ValueError("A drive root cannot be used as Holding")
    for root in filter(None, roots):
        live = canonical(root)
        if target.is_relative_to(live) or live.is_relative_to(target):
            raise ValueError("Holding must be separate from game-visible mod roots")
    return target


def plain(path: Path, *, directory: bool = False) -> os.stat_result:
    info = path.lstat()
    if (
        stat.S_ISLNK(info.st_mode)
        or getattr(info, "st_file_attributes", 0) & 0x400
        or not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))
    ):
        raise ValueError(f"Unsupported link or special file: {path}")
    return info


def tree_manifest(
    root: Path, cancelled: Callable[[], bool] = lambda: False
) -> Manifest:
    plain(root, directory=True)
    result: Manifest = {}

    def failed(error: OSError) -> None:
        raise error

    for folder, directories, files in os.walk(root, followlinks=False, onerror=failed):
        for name in sorted(directories):
            path = Path(folder) / name
            plain(path, directory=True)
            result[path.relative_to(root).as_posix() + "/"] = (-1, "")
        for name in sorted(files):
            if cancelled():
                raise InterruptedError("Holding transfer cancelled")
            path = Path(folder) / name
            before = plain(path)
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                while block := stream.read(1024 * 1024):
                    if cancelled():
                        raise InterruptedError("Holding transfer cancelled")
                    digest.update(block)
            after = plain(path)
            if (before.st_size, before.st_mtime_ns, before.st_ino) != (
                after.st_size,
                after.st_mtime_ns,
                after.st_ino,
            ):
                raise ValueError("Source changed while hashing")
            result[path.relative_to(root).as_posix()] = (
                after.st_size,
                digest.hexdigest(),
            )
    return result


def _copy_manifest(
    source: Path, stage: Path, manifest: Manifest, cancelled: Callable[[], bool]
) -> None:
    stage.mkdir()
    for relative, (size, _) in sorted(manifest.items()):
        if cancelled():
            raise InterruptedError("Holding transfer cancelled")
        path = Path(relative)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError("Invalid manifest path")
        target = stage / path
        if size == -1:
            plain(source / path, directory=True)
            target.mkdir(parents=True, exist_ok=True)
            continue
        plain(source / path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with (source / path).open("rb") as src, target.open("xb") as dst:
            while block := src.read(1024 * 1024):
                if cancelled():
                    raise InterruptedError("Holding transfer cancelled")
                dst.write(block)
        shutil.copystat(source / path, target, follow_symlinks=False)


def preserve(
    item: HoldingItem,
    destination: Path,
    local: str,
    workshop: str,
    cancelled: Callable[[], bool],
    planned: Path | None = None,
) -> tuple[Path, Manifest]:
    """Publish an unchanged complete copy; never overwrite a retained directory."""
    source = validate_source(item, local, workshop)
    target = validate_destination(destination, [local, workshop])
    target.mkdir(parents=True, exist_ok=True)
    plain(target, directory=True)
    token = uuid4().hex
    stage = target / (".rimsort-transfer-" + token)
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", item.name).strip(" .")[:80] or "Mod"
    identity = item.workshop_id or source.name
    identity = re.sub(r"[^\w.-]", "_", identity)[:60]
    retained = planned or target / f"{name} [{identity}] {token[:8]}"
    if retained.parent.resolve() != target or retained.exists():
        raise ValueError("Holding destination already exists or escaped its root")
    manifest = tree_manifest(source, cancelled)
    try:
        _copy_manifest(source, stage, manifest, cancelled)
        if tree_manifest(stage, cancelled) != manifest:
            raise ValueError("Copied files do not match the original")
        if tree_manifest(source, cancelled) != manifest:
            raise ValueError("Source changed during preservation")
        if retained.exists():
            raise FileExistsError(retained)
        stage.rename(retained)
    except BaseException:
        if stage.is_dir() and not stage.is_symlink() and not stage.is_junction():
            shutil.rmtree(stage)
        raise
    return retained, manifest


def remove_local_original(
    item: HoldingItem,
    retained: Path,
    manifest: Manifest,
    local: str,
    workshop: str,
    cancelled: Callable[[], bool],
    checkpoint: Callable[[Path], None] = lambda path: None,
) -> None:
    """Remove only a verified local source; preserve changed content for recovery."""
    if item.workshop:
        raise ValueError("Workshop originals require confirmed unsubscribe cleanup")
    remove_verified_original(
        item, retained, manifest, (local, workshop), cancelled, checkpoint
    )


def remove_verified_original(
    item: HoldingItem,
    retained: Path,
    manifest: Manifest,
    roots: tuple[str, str],
    cancelled: Callable[[], bool],
    checkpoint: Callable[[Path], None] = lambda path: None,
) -> None:
    """Remove an unchanged original; callers must confirm Workshop unsubscribe first."""
    local, workshop = roots
    source = validate_source(item, local, workshop)
    if tree_manifest(retained, cancelled) != manifest:
        raise ValueError("Retained copy changed; original was not removed")
    if tree_manifest(source, cancelled) != manifest:
        raise ValueError("Source changed; original was not removed")
    quarantine = source.with_name(".rimsort-move-" + uuid4().hex)
    checkpoint(quarantine)
    source.rename(quarantine)
    try:
        if tree_manifest(quarantine, cancelled) != manifest:
            raise ValueError("Source changed while moving")
        if cancelled():
            raise InterruptedError("Holding transfer cancelled")
        plain(quarantine, directory=True)
        expected = workshop if item.workshop else local
        if quarantine.parent != canonical(expected):
            raise ValueError("Original removal escaped its root")
        shutil.rmtree(quarantine)
    except BaseException:
        if quarantine.exists() and not source.exists():
            quarantine.rename(source)
        raise
