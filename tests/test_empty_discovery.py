"""Offline setup tests using synthetic account and discovery results."""

import sys
from importlib import import_module
from types import ModuleType, SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch


PACKAGE = "custom_components.eufy_robovac_s1_pro"
VACUUM = {"devId": "vacuum", "localKey": "unused"}
MATCH = {"ip": "vacuum.invalid"}


class ConfigEntryNotReady(Exception):
    pass


class ConfigEntryAuthFailed(Exception):
    pass


class InvalidKey(Exception):
    pass


class SetupTestCase(IsolatedAsyncioTestCase):
    def setUp(self):
        self.discover = AsyncMock()
        self.coordinator = Mock(async_config_entry_first_refresh=AsyncMock())
        self.make_coordinator = Mock(return_value=self.coordinator)
        self.cloud = Mock()
        stubs = {
            "homeassistant": ModuleType("homeassistant"),
            "homeassistant.config_entries": SimpleNamespace(ConfigEntry=object),
            "homeassistant.core": SimpleNamespace(HomeAssistant=object),
            "homeassistant.const": SimpleNamespace(CONF_EMAIL="email", CONF_PASSWORD="password"),
            "homeassistant.exceptions": SimpleNamespace(
                ConfigEntryNotReady=ConfigEntryNotReady, ConfigEntryAuthFailed=ConfigEntryAuthFailed
            ),
            f"{PACKAGE}.tuya": SimpleNamespace(InvalidKey=InvalidKey),
            f"{PACKAGE}.discovery": Mock(discover=self.discover),
            f"{PACKAGE}.coordinators": Mock(EufyTuyaDataUpdateCoordinator=self.make_coordinator),
            f"{PACKAGE}.eufy_local_id_grabber.clients": self.cloud,
        }
        self.enterContext(patch.dict(sys.modules, stubs))
        # Bind setup to the stubs even if another test already imported it.
        sys.modules.pop(PACKAGE, None)
        self.integration = import_module(PACKAGE)
        self.entry = SimpleNamespace(
            entry_id="entry", data={"email": "test@example.invalid", "password": "unused"}
        )
        self.hass = Mock(data={}, async_add_executor_job=AsyncMock())
        self.forward = AsyncMock()
        self.hass.config_entries.async_forward_entry_setups = self.forward

    def assert_setup_succeeded(self, expected_devices):
        integration = self.integration
        data = self.hass.data[integration.DOMAIN][self.entry.entry_id]
        self.assertEqual(data[integration.CONF_DISCOVERED_DEVICES], expected_devices)
        self.forward.assert_awaited_once_with(self.entry, integration.PLATFORMS)


class TestEmptyDiscovery(SetupTestCase):
    async def setup_entry(self, devices_by_home, found):
        self.hass.async_add_executor_job.side_effect = [
            {"id": "user", "phone_code": "unused"},
            [{"groupId": group} for group in devices_by_home],
            *devices_by_home.values(),
        ]
        self.discover.return_value = found
        return await self.integration.async_setup_entry(self.hass, self.entry)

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


class TestOfflineSetup(SetupTestCase):
    def setUp(self):
        super().setUp()
        self.discover.side_effect = lambda: {"vacuum": MATCH}
        self.hass.async_add_executor_job.side_effect = lambda fn, *args: fn(*args)
        self.update = self.hass.config_entries.async_update_entry
        self.update.side_effect = lambda entry, *, data: setattr(entry, "data", data)
        self.login = self.cloud.EufyHomeSession.return_value.get_user_info
        self.login.side_effect = ConnectionError("synthetic offline error")
        self.tuya = self.cloud.TuyaAPISession.return_value
        self.entry.data["local_devices"] = {
            "home-vacuum": {"DEVICE_ID": "vacuum", "LOCAL_KEY": "a" * 16}
        }

    def enable_cloud(self):
        self.login.side_effect = None
        self.login.return_value = {"id": "user", "phone_code": "unused"}
        self.tuya.list_homes.return_value = [{"groupId": "home"}]
        self.tuya.list_devices.return_value = [
            {"devId": "vacuum", "localKey": "b" * 16, "other": "discard"}
        ]

    async def setup_entry(self):
        return await self.integration.async_setup_entry(self.hass, self.entry)

    def assert_offline(self):
        self.cloud.EufyHomeSession.assert_not_called()
        self.cloud.TuyaAPISession.assert_not_called()
        self.hass.async_add_executor_job.assert_not_awaited()
        self.update.assert_not_called()

    async def test_cached_setup_does_not_need_account_fields(self):
        self.entry.data = {"local_devices": self.entry.data["local_devices"]}
        self.assertTrue(await self.setup_entry())
        self.assert_offline()
        self.assertEqual(self.make_coordinator.call_args.kwargs["local_key"], "a" * 16)
        self.assert_setup_succeeded({"home-vacuum": {self.integration.CONF_COORDINATOR: self.coordinator}})

    async def test_single_device_id_and_local_key_are_sufficient(self):
        self.entry.data = {"DEVICE_ID": "vacuum", "LOCAL_KEY": "a" * 16}
        self.assertTrue(await self.setup_entry())
        self.assert_offline()
        self.assertEqual(self.make_coordinator.call_args.kwargs["device_id"], "vacuum")
        self.assertEqual(self.make_coordinator.call_args.kwargs["local_key"], "a" * 16)

    async def test_legacy_entry_persists_keys_for_offline_reload(self):
        del self.entry.data["local_devices"]
        original = self.entry.data.copy()
        self.enable_cloud()
        self.assertTrue(await self.setup_entry())
        self.update.assert_called_once()
        self.assertEqual(self.entry.data, {
            **original, "local_devices": {"home-vacuum": {"DEVICE_ID": "vacuum", "LOCAL_KEY": "b" * 16}}
        })

        self.hass.data.clear()
        self.cloud.reset_mock()
        self.hass.async_add_executor_job.reset_mock()
        self.update.reset_mock()
        self.forward.reset_mock()
        self.login.side_effect = ConnectionError("synthetic offline error")
        self.discover.side_effect = lambda: {"vacuum": {"ip": "moved.invalid"}}
        self.assertTrue(await self.setup_entry())
        self.assert_offline()
        self.assertEqual(self.make_coordinator.call_args.kwargs["host"], "moved.invalid")
        self.assertEqual(self.make_coordinator.call_args.kwargs["local_key"], "b" * 16)
        self.assert_setup_succeeded({"home-vacuum": {self.integration.CONF_COORDINATOR: self.coordinator}})

    async def test_no_lan_match_does_not_refresh_keys(self):
        self.discover.side_effect = lambda: {}
        with self.assertRaises(ConfigEntryNotReady):
            await self.setup_entry()
        self.discover.assert_awaited_once_with()
        self.assert_offline()
        self.forward.assert_not_called()

    async def test_local_connection_error_does_not_refresh_keys(self):
        self.coordinator.async_config_entry_first_refresh.side_effect = ConnectionError()
        self.assertTrue(await self.setup_entry())
        self.assert_offline()
        self.assert_setup_succeeded({"home-vacuum": {self.integration.CONF_COORDINATOR: self.coordinator}})

    async def test_constructor_error_is_not_a_key_rejection_or_refresh_failure(self):
        self.make_coordinator.side_effect = RuntimeError()
        with self.assertRaises(RuntimeError):
            await self.setup_entry()
        self.assert_offline()
        self.forward.assert_not_called()

    async def test_missing_key_and_cloud_offline_is_retryable(self):
        del self.entry.data["local_devices"]["home-vacuum"]["LOCAL_KEY"]
        with self.assertRaises(ConfigEntryNotReady):
            await self.setup_entry()
        self.login.assert_called_once_with()
        self.update.assert_not_called()
        self.forward.assert_not_called()
        self.assertEqual(self.hass.data, {})

    async def test_rejected_key_refreshes_and_persists_replacement(self):
        self.enable_cloud()
        self.make_coordinator.side_effect = [InvalidKey(), self.coordinator]
        self.assertTrue(await self.setup_entry())
        self.assertEqual(
            [call.kwargs["local_key"] for call in self.make_coordinator.call_args_list],
            ["a" * 16, "b" * 16],
        )
        self.login.assert_called_once_with()
        self.discover.assert_awaited_once_with()
        self.assertEqual(self.entry.data["local_devices"]["home-vacuum"]["LOCAL_KEY"], "b" * 16)
        self.assert_setup_succeeded({"home-vacuum": {self.integration.CONF_COORDINATOR: self.coordinator}})

    async def test_rejected_key_and_cloud_offline_preserves_entry(self):
        self.coordinator.async_config_entry_first_refresh.side_effect = InvalidKey()
        with self.assertRaises(ConfigEntryNotReady):
            await self.setup_entry()
        self.coordinator.async_config_entry_first_refresh.assert_awaited_once_with()
        self.login.assert_called_once_with()
        self.assertEqual(self.entry.data["local_devices"]["home-vacuum"]["LOCAL_KEY"], "a" * 16)
        self.update.assert_not_called()
        self.forward.assert_not_called()

    async def test_rejected_replacement_is_not_saved_or_retried(self):
        self.enable_cloud()
        wrapped = ConfigEntryNotReady()
        wrapped.__cause__ = InvalidKey()
        self.coordinator.async_config_entry_first_refresh.side_effect = [wrapped, ConfigEntryAuthFailed()]
        with self.assertRaises(ConfigEntryNotReady):
            await self.setup_entry()
        self.login.assert_called_once_with()
        self.assertEqual(self.make_coordinator.call_count, 2)
        self.update.assert_not_called()
        self.forward.assert_not_called()

    async def test_offline_cloud_does_not_block_another_usable_device(self):
        self.entry.data["local_devices"]["second-other"] = {"DEVICE_ID": "other"}
        self.discover.side_effect = lambda: {"vacuum": MATCH, "other": {"ip": "other.invalid"}}
        self.assertTrue(await self.setup_entry())
        self.login.assert_called_once_with()
        self.make_coordinator.assert_called_once()
        self.update.assert_not_called()
        self.assert_setup_succeeded({"home-vacuum": {self.integration.CONF_COORDINATOR: self.coordinator}})

    async def test_refresh_preserves_another_homes_working_key(self):
        self.enable_cloud()
        other = {"DEVICE_ID": "other", "LOCAL_KEY": "c" * 16}
        self.entry.data["local_devices"]["second-other"] = other
        self.discover.side_effect = lambda: {"vacuum": MATCH, "other": {"ip": "other.invalid"}}
        other_coordinator = Mock(async_config_entry_first_refresh=AsyncMock())
        self.make_coordinator.side_effect = [InvalidKey(), other_coordinator, self.coordinator]
        self.assertTrue(await self.setup_entry())
        self.assert_setup_succeeded({
            "home-vacuum": {self.integration.CONF_COORDINATOR: self.coordinator},
            "second-other": {self.integration.CONF_COORDINATOR: other_coordinator},
        })
        self.assertEqual(self.entry.data["local_devices"]["second-other"], other)
        self.assertEqual(self.entry.data["local_devices"]["home-vacuum"]["LOCAL_KEY"], "b" * 16)
        other_coordinator.async_config_entry_first_refresh.assert_awaited_once_with()

    async def test_partial_cloud_lookup_failure_does_not_overwrite_cache(self):
        self.enable_cloud()
        self.tuya.list_homes.return_value.append({"groupId": "second"})
        self.tuya.list_devices.side_effect = [self.tuya.list_devices.return_value, ConnectionError()]
        self.make_coordinator.side_effect = InvalidKey()
        with self.assertRaises(ConfigEntryNotReady):
            await self.setup_entry()
        self.update.assert_not_called()
        self.forward.assert_not_called()
