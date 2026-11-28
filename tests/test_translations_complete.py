"""Every entity gets its name from the translations, so a missing key is an
entity without a name. Checked here rather than found on a dashboard."""

from __future__ import annotations

import importlib
import json
import re
from pathlib import Path

import pytest

from custom_components.audiconnect.audi_connect_account import COMMAND_STATUSES
from custom_components.audiconnect.preheat import MODES

ROOT = Path(__file__).resolve().parent.parent / "custom_components" / "audiconnect"
PLATFORMS = (
    "binary_sensor",
    "button",
    "climate",
    "device_tracker",
    "lock",
    "number",
    "select",
    "sensor",
    "switch",
    "time",
)


def _load(name: str) -> dict:
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


EN = _load("translations/en.json")
FR = _load("translations/fr.json")
STRINGS = _load("strings.json")


def _keys_used(platform: str) -> set[str]:
    """Translation keys a platform can ask for: one per entity description,
    plus the ones written out on a class."""
    module = importlib.import_module(f"custom_components.audiconnect.{platform}")
    keys: set[str] = set()
    for value in vars(module).values():
        if isinstance(value, (tuple, list)) and value and hasattr(value[0], "key"):
            keys.update(d.key for d in value if hasattr(d, "name"))
    source = (ROOT / f"{platform}.py").read_text(encoding="utf-8")
    keys.update(re.findall(r'_attr_translation_key = "([a-z0-9_]+)"', source))
    for constant in re.findall(r"_attr_translation_key = (_[A-Z_]+)\b", source):
        keys.add(getattr(module, constant))
    return keys


@pytest.mark.parametrize("platform", PLATFORMS)
@pytest.mark.parametrize(("language", "translations"), [("en", EN), ("fr", FR)])
def test_every_entity_has_a_name(platform, language, translations):
    used = _keys_used(platform)
    assert used, f"no translation keys found for {platform}"
    named = translations["entity"].get(platform, {})
    missing = sorted(k for k in used if not named.get(k, {}).get("name"))
    assert not missing, f"{language}: {platform} entities without a name: {missing}"


def test_english_and_french_name_the_same_entities():
    assert {p: sorted(v) for p, v in EN["entity"].items()} == {
        p: sorted(v) for p, v in FR["entity"].items()
    }


def test_strings_json_is_the_english_file():
    assert STRINGS == EN


@pytest.mark.parametrize("translations", [EN, FR])
def test_enumerated_states_are_all_translated(translations):
    command = translations["entity"]["sensor"]["last_command"]["state"]
    assert sorted(command) == sorted(COMMAND_STATUSES)
    mode = translations["entity"]["select"]["preheat_mode"]["state"]
    assert sorted(mode) == sorted(MODES)


@pytest.mark.parametrize("translations", [EN, FR])
def test_the_repair_and_the_option_have_their_text(translations):
    issue = translations["issues"]["polling_failed"]
    assert "{count}" in issue["description"] and "{error}" in issue["description"]
    init = translations["options"]["step"]["init"]
    assert init["data"]["adaptive_polling"]
    assert init["data_description"]["adaptive_polling"]


def test_french_distinguishes_the_defrost_switch_from_the_setting():
    switch = FR["entity"]["switch"]
    assert switch["window_heating_active"]["name"] == "Dégivrage"
    assert switch["climatisation_window_heating"]["name"] != "Dégivrage"
