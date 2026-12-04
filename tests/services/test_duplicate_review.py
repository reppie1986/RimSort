from pathlib import Path
from unittest.mock import patch

import pytest

from app.models.metadata.metadata_structure import (
    AboutXmlMod,
    CaseInsensitiveStr,
    ListedMod,
    ModType,
)
from app.services.duplicate_review import DuplicateReviewStore, collect_groups


def make_copy(
    path: Path,
    package: str = "test.mod",
    source: ModType = ModType.LOCAL,
    versions: set[str] | None = None,
    workshop: str = "",
) -> AboutXmlMod:
    about = path / "About"
    about.mkdir(parents=True)
    (about / "About.xml").write_text("<ModMetaData/>", encoding="utf-8")
    if workshop:
        (about / "PublishedFileId.txt").write_text(workshop, encoding="utf-8")
    return AboutXmlMod(
        name=path.name,
        package_id=CaseInsensitiveStr(package),
        _mod_path=path,
        _mod_type=source,
        supported_versions=versions or {"1.7"},
    )


def test_group_identity_preserves_physical_copies_and_active_context(
    tmp_path: Path,
) -> None:
    workshop = make_copy(tmp_path / "Workshop", "Test.Mod", ModType.STEAM_WORKSHOP)
    local = make_copy(tmp_path / "Local", "test.mod")
    metadata: dict[str, ListedMod] = {m.uuid: m for m in (workshop, local)}
    before = dict(metadata)
    group = collect_groups(metadata, {local.uuid}, "1.7")[0]
    assert group.reasons == ("package",)
    assert len(group.copies) == 2
    assert {m.key for m in group.copies if m.active} == {local.uuid}
    assert metadata == before
    assert group.priority == "compare"


def test_same_workshop_different_packages_requires_investigation(
    tmp_path: Path,
) -> None:
    a = make_copy(tmp_path / "a", "one.mod", workshop="1234")
    b = make_copy(tmp_path / "b", "two.mod", workshop="1234")
    group = collect_groups({m.uuid: m for m in (a, b)}, set(), "1.7")[0]
    assert group.reasons == ("workshop",)
    assert group.priority == "investigate"


def test_transitive_identity_group_retains_all_reasons(tmp_path: Path) -> None:
    a = make_copy(tmp_path / "a", "one.mod", workshop="1234")
    b = make_copy(tmp_path / "b", "one.mod", workshop="5678")
    c = make_copy(tmp_path / "c", "two.mod", workshop="5678")
    groups = collect_groups({m.uuid: m for m in (a, b, c)}, set(), "1.7")
    assert len(groups) == 1
    assert groups[0].reasons == ("package", "workshop")
    assert len(groups[0].copies) == 3


def test_easy_priority_is_only_ordering_not_preference(tmp_path: Path) -> None:
    a = make_copy(tmp_path / "a", source=ModType.STEAM_WORKSHOP, versions={"1.5"})
    b = make_copy(tmp_path / "b")
    group = collect_groups({m.uuid: m for m in (a, b)}, set(), "1.7")[0]
    assert group.priority == "easy"
    store = DuplicateReviewStore(tmp_path / "review.json")
    assert store.record(group) is None
    assert not store.path.exists()


def test_names_and_missing_package_ids_do_not_establish_duplicates(
    tmp_path: Path,
) -> None:
    a = make_copy(tmp_path / "a", "missing.packageid")
    b = make_copy(tmp_path / "b", "missing.packageid")
    a.name = b.name = "Same display name"
    assert collect_groups({m.uuid: m for m in (a, b)}, set(), "1.7") == []


def test_review_persists_but_metadata_changes_reopen_it(tmp_path: Path) -> None:
    a = make_copy(tmp_path / "a")
    b = make_copy(tmp_path / "b")
    metadata: dict[str, ListedMod] = {m.uuid: m for m in (a, b)}
    group = collect_groups(metadata, set(), "1.7")[0]
    store = DuplicateReviewStore(tmp_path / "review.json")
    store.save([group], "resolved")
    store = DuplicateReviewStore(store.path)
    assert store.record(group) is not None
    b.supported_versions = {"1.6"}
    changed = collect_groups(metadata, set(), "1.7")[0]
    assert changed.key == group.key
    assert store.record(changed) is None


def test_preference_requires_one_explicit_member_and_failed_write_is_atomic(
    tmp_path: Path,
) -> None:
    copies = [make_copy(tmp_path / name) for name in ("a", "b")]
    group = collect_groups({m.uuid: m for m in copies}, set(), "1.7")[0]
    store = DuplicateReviewStore(tmp_path / "review.json")
    with pytest.raises(ValueError):
        store.save([group], "preferred", "not-a-group-member")
    with (
        patch("app.services.duplicate_review.atomic_json_dump", side_effect=OSError),
        pytest.raises(OSError),
    ):
        store.save([group], "resolved")
    assert store.records == {}
    store.save([group], "preferred", copies[0].uuid)
    assert store.record(group) == {
        "fingerprint": group.fingerprint,
        "state": "preferred",
        "preferred": copies[0].uuid,
    }


def test_official_content_remains_outside_a1(tmp_path: Path) -> None:
    a = make_copy(tmp_path / "a", source=ModType.LUDEON)
    b = make_copy(tmp_path / "b")
    assert collect_groups({m.uuid: m for m in (a, b)}, set(), "1.7") == []


@pytest.mark.parametrize("source", [ModType.GIT, ModType.STEAM_CMD])
def test_local_source_family_matches_existing_rimsort_filter(
    tmp_path: Path, source: ModType
) -> None:
    a = make_copy(tmp_path / "a", source=source)
    b = make_copy(tmp_path / "b", source=ModType.STEAM_WORKSHOP)
    assert len(collect_groups({m.uuid: m for m in (a, b)}, set(), "1.7")) == 1
