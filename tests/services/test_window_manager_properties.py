"""Scenarios are not About.xml mods and need no invented mod identity."""

from unittest.mock import MagicMock

import pytest

from app.models.metadata.metadata_factory import create_scenario_mod
from app.models.metadata.metadata_structure import (
    AboutXmlMod,
    CaseInsensitiveStr,
    ListedMod,
    ModType,
    ScenarioMod,
)
from app.services.window_manager import WindowManager
from app.utils.constants import DEFAULT_MISSING_PACKAGEID
from app.utils.ignore_manager import IgnoreManager


@pytest.mark.parametrize("valid", [True, False])
@pytest.mark.parametrize("source", [ModType.LOCAL, ModType.STEAM_WORKSHOP])
def test_scenarios_do_not_trigger_missing_mod_properties(
    monkeypatch: pytest.MonkeyPatch, valid: bool, source: ModType
) -> None:
    scenario = ScenarioMod(name="Colony Builder", valid=valid, _mod_type=source)
    missing_id = AboutXmlMod(
        name="Missing ID", package_id=CaseInsensitiveStr(DEFAULT_MISSING_PACKAGEID)
    )
    broken = ListedMod(name="Unrecognised folder", valid=False)
    normal = AboutXmlMod(
        name="Normal mod", package_id=CaseInsensitiveStr("example.mod")
    )
    metadata = MagicMock()
    metadata.mods_metadata = {
        "scenario": scenario,
        "missing_id": missing_id,
        "broken": broken,
        "normal": normal,
    }
    monkeypatch.setattr(IgnoreManager, "load_ignored_mods", list)
    windows = WindowManager(metadata)
    for _ in range(3):
        assert windows.get_missing_packageid_paths() == ["missing_id", "broken"]
        assert windows.get_missing_publishfieldid_paths() == [
            "missing_id",
            "broken",
            "normal",
        ]
    assert scenario.valid is valid
    assert not hasattr(scenario, "package_id")


def test_parsed_standalone_scenario_needs_no_package_or_workshop_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    valid, scenario = create_scenario_mod(
        {
            "meta": {"gameVersion": "1.0.2282"},
            "scenario": {
                "name": "Colony Builder",
                "summary": "Build a colony",
                "description": "A standalone scenario",
            },
        }
    )
    assert valid
    metadata = MagicMock()
    metadata.mods_metadata = {"scenario": scenario}
    monkeypatch.setattr(IgnoreManager, "load_ignored_mods", list)
    windows = WindowManager(metadata)
    assert not windows.get_missing_packageid_paths()
    assert not windows.get_missing_publishfieldid_paths()
