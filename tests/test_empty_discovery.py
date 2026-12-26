"""Offline setup tests using synthetic account and discovery results."""

import sys
from importlib import import_module
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from homeassistant.config_entries import ConfigEntry
from homeassistant.exceptions import ConfigEntryNotReady


PACKAGE = "custom_components.eufy_robovac_s1_pro"
VACUUM = {"devId": "vacuum", "localKey": "unused"}
MATCH = {"ip": "vacuum.invalid"}


class TestEmptyDiscovery(IsolatedAsyncioTestCase):
    def setUp(self):
        self.discover = AsyncMock()
        self.coordinator = Mock(async_config_entry_first_refresh=AsyncMock())
        self.make_coordinator = Mock(return_value=self.coordinator)
        stubs = {
            f"{PACKAGE}.discovery": Mock(discover=self.discover),
            f"{PACKAGE}.coordinators": Mock(EufyTuyaDataUpdateCoordinator=self.make_coordinator),
            f"{PACKAGE}.eufy_local_id_grabber.clients": Mock(),
        }
        self.enterContext(patch.dict(sys.modules, stubs))
        # Bind setup to the stubs even if another test already imported it.
        sys.modules.pop(PACKAGE, None)
        self.integration = import_module(PACKAGE)
        self.entry = Mock(
            spec=ConfigEntry, entry_id="entry", data={"email": "test@example.invalid", "password": "unused"}
        )
        self.hass = Mock(data={}, async_add_executor_job=AsyncMock())
        self.forward = AsyncMock()
        self.hass.config_entries.async_forward_entry_setups = self.forward

    async def setup_entry(self, devices_by_home, found):
        self.hass.async_add_executor_job.side_effect = [
            {"id": "user", "phone_code": "unused"},
            [{"groupId": group} for group in devices_by_home],
            *devices_by_home.values(),
        ]
        self.discover.return_value = found
        return await self.integration.async_setup_entry(self.hass, self.entry)

    def assert_setup_succeeded(self, expected_devices):
        integration = self.integration
        data = self.hass.data[integration.DOMAIN][self.entry.entry_id]
        self.assertEqual(data[integration.CONF_DISCOVERED_DEVICES], expected_devices)
        self.forward.assert_awaited_once_with(self.entry, integration.PLATFORMS)

    async def test_empty_discovery_then_success_on_next_setup(self):
        account = {"home": [VACUUM]}
        with self.assertRaises(ConfigEntryNotReady):
            await self.setup_entry(account, {})

        self.discover.assert_awaited_once_with()
        self.make_coordinator.assert_not_called()
        self.forward.assert_not_called()
        self.assertEqual(self.hass.data, {})

        self.assertTrue(await self.setup_entry(account, {"vacuum": MATCH}))
        self.assertEqual(self.discover.await_count, 2)
        self.make_coordinator.assert_called_once()
        self.coordinator.async_config_entry_first_refresh.assert_awaited_once()
        self.assert_setup_succeeded({"home-vacuum": {self.integration.CONF_COORDINATOR: self.coordinator}})

    async def test_unrelated_discovery_clears_only_stale_entry(self):
        integration = self.integration
        other_entry = {"other": {}}
        self.hass.data[integration.DOMAIN] = {
            **other_entry,
            self.entry.entry_id: {integration.CONF_DISCOVERED_DEVICES: {"stale": {}}},
        }
        with self.assertRaises(ConfigEntryNotReady):
            await self.setup_entry({"home": [VACUUM]}, {"unrelated": {"ip": "other.invalid"}})

        self.make_coordinator.assert_not_called()
        self.forward.assert_not_called()
        self.assertEqual(self.hass.data[integration.DOMAIN], other_entry)

    async def test_partial_match_in_later_home(self):
        account = {"first": [{"devId": "offline", "localKey": "unused"}], "second": [VACUUM]}
        self.assertTrue(await self.setup_entry(account, {"vacuum": MATCH}))
        self.make_coordinator.assert_called_once()
        self.assert_setup_succeeded({"second-vacuum": {self.integration.CONF_COORDINATOR: self.coordinator}})

    async def test_no_candidates_still_forwards_platforms(self):
        self.assertTrue(await self.setup_entry({"home": []}, {}))
        self.make_coordinator.assert_not_called()
        self.assert_setup_succeeded({})
