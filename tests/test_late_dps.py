"""Exercise the real conditional platforms with local, synchronous DPS callbacks."""

import asyncio
import sys
from importlib import import_module
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

import pytest


class FakeCoordinator:
    def __init__(self, device_id, data=None):
        self.tuya_client = SimpleNamespace(device_id=device_id)
        self.data = data
        self.listeners = []

    def async_add_listener(self, listener):
        self.listeners.append(listener)
        return lambda: self.listeners.remove(listener)

    def update(self, dps):
        # The integration merges incremental reports before notifying listeners.
        self.data = None if dps is None else {**(self.data or {}), **dps}
        for listener in list(self.listeners):
            listener()


class FakeEntry:
    entry_id = "synthetic"

    def __init__(self):
        self.removers = []

    def async_on_unload(self, remove):
        self.removers.append(remove)

    def unload(self):
        for remove in self.removers:
            remove()
        self.removers.clear()


class FakeCoordinatorEntity:
    def __init__(self, coordinator):
        self.coordinator = coordinator

    @property
    def name(self):
        return self._attr_name


@pytest.fixture(scope="module")
def platforms():
    """Load platform modules, constants and the ID mixin without running __init__."""
    root = Path(__file__).resolve().parents[1] / "custom_components" / "eufy_robovac_s1_pro"
    package = ModuleType("late_dps")
    package.__path__ = [str(root)]
    stubs = {
        "late_dps": package,
        "late_dps.coordinators": SimpleNamespace(EufyTuyaDataUpdateCoordinator=FakeCoordinator),
        "homeassistant": ModuleType("homeassistant"),
        "homeassistant.core": SimpleNamespace(HomeAssistant=object, callback=lambda fn: fn),
        "homeassistant.config_entries": SimpleNamespace(ConfigEntry=FakeEntry),
        "homeassistant.helpers.entity": SimpleNamespace(
            DeviceInfo=dict, EntityCategory=SimpleNamespace(CONFIG="config")
        ),
        "homeassistant.helpers.entity_platform": SimpleNamespace(AddEntitiesCallback=object),
        "homeassistant.helpers.update_coordinator": SimpleNamespace(
            CoordinatorEntity=FakeCoordinatorEntity
        ),
        "homeassistant.components.switch": SimpleNamespace(SwitchEntity=object),
        "homeassistant.components.number": SimpleNamespace(NumberEntity=object),
        "homeassistant.components.button": SimpleNamespace(ButtonEntity=object),
    }
    with patch.dict(sys.modules, stubs):
        yield {
            name: import_module(f"late_dps.{name}")
            for name in ("const", "switch", "number", "button")
        }


def setup_platforms(platforms, *devices):
    const = platforms["const"]
    entry = FakeEntry()
    discovered = {
        f"home-{device.tuya_client.device_id}": {const.CONF_COORDINATOR: device}
        for device in devices
    }
    hass = SimpleNamespace(
        data={const.DOMAIN: {entry.entry_id: {const.CONF_DISCOVERED_DEVICES: discovered}}}
    )
    added = {"switch": [], "number": [], "button": []}
    for name, entities in added.items():
        asyncio.run(platforms[name].async_setup_entry(hass, entry, entities.extend))
    return entry, added


def ids(entities):
    return [entity.unique_id for entity in entities]


def test_initial_discovery_and_later_item(platforms):
    device = FakeCoordinator("a", {"156": False, "111": 0, "115": "", "112": 0})
    _, added = setup_platforms(platforms, device)
    assert ids(added["switch"]) == ["a-auto-return_cleaning"]
    assert ids(added["number"]) == ["a-volume"]
    assert ids(added["button"]) == ["a-side_brush_reset"]

    device.update({"156": True, "111": 7, "112": 1, "114": 0})
    assert ids(added["switch"]) == ["a-auto-return_cleaning"]
    assert ids(added["number"]) == ["a-volume"]
    assert ids(added["button"]) == ["a-side_brush_reset", "a-filter_reset"]


@pytest.mark.parametrize("initial", [None, {}])
def test_late_first_data_and_repeated_reports(platforms, initial):
    device = FakeCoordinator("a", initial)
    _, added = setup_platforms(platforms, device)
    device.update(None)
    device.update({})
    device.update({"104": 50})
    assert not any(added.values())

    device.update({"156": False})
    assert ids(added["switch"]) == ["a-auto-return_cleaning"]
    assert added["switch"][0].is_on is False
    assert not added["number"] and not added["button"]

    device.update({"111": 0})
    assert ids(added["number"]) == ["a-volume"]
    assert added["number"][0].native_value == 0
    device.update({"111": 0})
    device.update(None)
    device.update({"156": True, "111": 5})
    assert ids(added["switch"]) == ["a-auto-return_cleaning"]
    assert ids(added["number"]) == ["a-volume"]
    assert not added["button"]


def test_reset_first_then_individual_status_dps(platforms):
    device = FakeCoordinator("a")
    _, added = setup_platforms(platforms, device)
    device.update({"115": ""})
    assert not added["button"]

    expected = []
    for status, slug, reset_value in [
        ("113", "main_brush", "MainBsh"),
        ("127", "sensor", "Sensor"),
        ("114", "filter", "Filter"),
        ("112", "side_brush", "SideBsh"),
    ]:
        device.update({status: 0})
        device.update({status: 0})
        expected.append(f"a-{slug}_reset")
        assert ids(added["button"]) == expected
        assert added["button"][-1].dp_value_to_set == reset_value
    assert not added["switch"] and not added["number"]


def test_status_before_reset_and_independent_devices(platforms):
    first = FakeCoordinator("a", {"111": 2, "112": 10})
    second = FakeCoordinator("b", {"115": "", "156": True})
    _, added = setup_platforms(platforms, first, second)
    first.update({"127": 5})
    assert not added["button"]

    second.update({"111": 0, "112": 10})
    assert ids(added["button"]) == ["b-side_brush_reset"]
    first.update({"115": "", "156": False})
    assert ids(added["button"]) == ["b-side_brush_reset", "a-side_brush_reset", "a-sensor_reset"]
    assert ids(added["switch"]) == ["b-auto-return_cleaning", "a-auto-return_cleaning"]
    assert ids(added["number"]) == ["a-volume", "b-volume"]


def test_unload_removes_pending_discovery(platforms):
    first = FakeCoordinator("a")
    second = FakeCoordinator("b", {"115": "", "112": 0})
    entry, added = setup_platforms(platforms, first, second)
    assert first.listeners and second.listeners
    entry.unload()
    assert not first.listeners and not second.listeners

    for device in (first, second):
        device.update({"111": 3, "156": True, "115": "", "114": 0})
    assert not added["switch"] and not added["number"]
    assert ids(added["button"]) == ["b-side_brush_reset"]
