"""Nondestructive duplicate grouping and per-instance review records."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path

from app.models.metadata.metadata_structure import AboutXmlMod, ListedMod, ModType
from app.utils.json_utils import atomic_json_dump

REVIEW_STATES = ("resolved", "keep_both", "ignored", "investigate", "preferred")
LOCAL_TYPES = {ModType.LOCAL, ModType.GIT, ModType.STEAM_CMD}


@dataclass(frozen=True)
class ReviewCopy:
    key: str
    name: str
    package_id: str
    workshop_id: str
    source: str
    versions: tuple[str, ...]
    active: bool
    valid: bool
    metadata_stamp: tuple[int, int]


@dataclass(frozen=True)
class DuplicateGroup:
    key: str
    copies: tuple[ReviewCopy, ...]
    reasons: tuple[str, ...]
    priority: str
    fingerprint: str


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _metadata_stamp(path: Path | None) -> tuple[int, int]:
    if path is not None:
        try:
            stat = (path / "About" / "About.xml").stat()
            return stat.st_mtime_ns, stat.st_size
        except OSError:
            pass
    return 0, 0


def collect_groups(
    metadata: Mapping[str, ListedMod], active_keys: set[str], target: str
) -> list[DuplicateGroup]:
    """Group existing Workshop/local copies without changing load resolution."""
    copies: dict[str, ReviewCopy] = {}
    identities: dict[str, list[str]] = defaultdict(list)
    for key, mod in metadata.items():
        if mod.mod_type not in LOCAL_TYPES | {ModType.STEAM_WORKSHOP}:
            continue
        package = str(mod.package_id).casefold() if isinstance(mod, AboutXmlMod) else ""
        if package in {"invalid.mod", "missing.packageid", ""}:
            package = ""
        copy = ReviewCopy(
            key=key,
            name=mod.name,
            package_id=package,
            workshop_id=mod.published_file_id or "",
            source=mod.mod_type.value,
            versions=tuple(sorted(mod.supported_versions)),
            active=key in active_keys,
            valid=mod.valid and bool(package),
            metadata_stamp=_metadata_stamp(mod.mod_path),
        )
        copies[key] = copy
        if package:
            identities["package:" + package].append(key)
        if copy.workshop_id:
            identities["workshop:" + copy.workshop_id].append(key)

    parent = {key: key for key in copies}

    def find(key: str) -> str:
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    for keys in identities.values():
        for key in keys[1:]:
            parent[find(key)] = find(keys[0])
    components: dict[str, list[ReviewCopy]] = defaultdict(list)
    for key, copy in copies.items():
        components[find(key)].append(copy)
    groups = []
    for members in components.values():
        if len(members) < 2:
            continue
        group_keys = {m.key for m in members}
        tokens = sorted(
            token
            for token, candidates in identities.items()
            if len(group_keys.intersection(candidates)) > 1
        )
        reasons = tuple(sorted({token.split(":", 1)[0] for token in tokens}))
        packages = {m.package_id for m in members if m.package_id}
        if not all(m.valid for m in members) or len(packages) > 1:
            priority = "investigate"
        elif (
            len(members) == 2
            and sum(m.source == ModType.STEAM_WORKSHOP.value for m in members) == 1
            and target
            and target != "Unknown"
            and sum(target in m.versions for m in members) == 1
        ):
            priority = "easy"
        else:
            priority = "compare"
        ordered = tuple(sorted(members, key=lambda m: (m.name.casefold(), m.key)))
        # Metadata observations reopen reviews; no asset-content verification is implied.
        fingerprint = _digest([asdict(m) for m in sorted(members, key=lambda m: m.key)])
        groups.append(
            DuplicateGroup(_digest(tokens), ordered, reasons, priority, fingerprint)
        )
    return sorted(groups, key=lambda g: (g.copies[0].name.casefold(), g.key))


class DuplicateReviewStore:
    """Persist review intent only, using the existing atomic JSON writer."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.records: dict[str, dict[str, str]] = {}
        self.view: dict[str, bool | int] = {}
        if path.is_file():
            payload = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict) or payload.get("version") != 1:
                raise ValueError("Unsupported duplicate review data")
            records = payload.get("records")
            if not isinstance(records, dict) or not all(
                isinstance(key, str)
                and isinstance(record, dict)
                and all(
                    isinstance(k, str) and isinstance(v, str) for k, v in record.items()
                )
                for key, record in records.items()
            ):
                raise ValueError("Invalid duplicate review records")
            self.records = records
            view = payload.get("view", {})
            if isinstance(view, dict):
                self.view = {
                    k: v
                    for k, v in view.items()
                    if isinstance(k, str) and isinstance(v, (bool, int))
                }

    def record(self, group: DuplicateGroup) -> dict[str, str] | None:
        record = self.records.get(group.key)
        if (
            record
            and record.get("fingerprint") == group.fingerprint
            and record.get("state") in REVIEW_STATES
            and (
                record.get("state") != "preferred"
                or record.get("preferred") in {copy.key for copy in group.copies}
            )
        ):
            return record
        return None

    def save(
        self, groups: list[DuplicateGroup], state: str, preferred: str = ""
    ) -> None:
        if state not in REVIEW_STATES:
            raise ValueError("Invalid duplicate review state")
        if state == "preferred" and (
            len(groups) != 1 or preferred not in {m.key for m in groups[0].copies}
        ):
            raise ValueError("Preference requires one explicit group member")
        updated = dict(self.records)
        for group in groups:
            updated[group.key] = {
                "fingerprint": group.fingerprint,
                "state": state,
                "preferred": preferred if state == "preferred" else "",
            }
        self._write(updated, self.view)
        self.records = updated

    def save_view(self, view: dict[str, bool | int]) -> None:
        self._write(self.records, view)
        self.view = view

    def _write(
        self, records: dict[str, dict[str, str]], view: dict[str, bool | int]
    ) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_json_dump(
            {"version": 1, "records": records, "view": view}, str(self.path), indent=2
        )
