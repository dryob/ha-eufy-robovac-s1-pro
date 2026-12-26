"""Offline regression tests for the integration's diagnostic output."""

import json
import sys
from contextlib import contextmanager
from importlib import import_module
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4


PACKAGE = "custom_components.eufy_robovac_s1_pro"
# A disposable marker that also fits the device's local key field.
MARKER = "x-" + uuid4().hex[:14]
EMAIL = f"{MARKER}@example.invalid"
HOST = f"{MARKER}.invalid"
DEVICE_ID = f"device-{MARKER}"
PASSWORD = f"password-{MARKER}"


class TestSafeDiagnostics(IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        # Keep discovery, vendor constants and cipher initialization out of imports.
        grabber = f"{PACKAGE}.eufy_local_id_grabber"
        stubs = {
            f"{PACKAGE}.discovery": Mock(),
            f"{grabber}.constants": Mock(
                EUFY_BASE_URL="https://example.invalid/",
                TUYA_INITIAL_BASE_URL="https://example.invalid/",
            ),
            f"{grabber}.crypto": Mock(),
        }
        cls.enterClassContext(patch.dict(sys.modules, stubs))
        cls.integration = import_module(PACKAGE)
        cls.flow = import_module(f"{PACKAGE}.config_flow")
        cls.clients = import_module(f"{grabber}.clients")
        cls.tuya = import_module(f"{PACKAGE}.tuya")

    def setUp(self):
        self.enterContext(patch.object(self.clients, "requests"))
        self.entry = Mock(entry_id=MARKER, data={"email": EMAIL, "password": PASSWORD})
        self.hass = Mock(data={}, async_add_executor_job=AsyncMock())

    def assert_redacted(self, text):
        self.assertFalse(MARKER in text, "Diagnostic contains a raw input marker")
        self.assertFalse(MARKER.encode().hex() in text.lower(), "Diagnostic contains a hex input marker")

    @contextmanager
    def safe_logs(self):
        with self.assertLogs(PACKAGE, level="DEBUG") as logs:
            yield
        for record, output in zip(logs.records, logs.output):
            self.assert_redacted(output)
            self.assert_redacted(repr(record.args))
            self.assertTrue(record.exc_info is None and record.stack_info is None)

    async def test_setup_matches_devices_and_continues_after_refresh_failure(self):
        integration = self.integration
        group = f"group-{MARKER}"
        self.hass.async_add_executor_job.side_effect = [
            {"id": MARKER, "phone_code": MARKER, "email": EMAIL},
            [{"groupId": group}],
            [
                {"devId": DEVICE_ID, "localKey": MARKER},
                {"devId": f"offline-{MARKER}", "localKey": MARKER},
            ],
        ]
        found = {DEVICE_ID: {"ip": HOST}, f"other-{MARKER}": {"ip": HOST}}
        coordinator = Mock(async_config_entry_first_refresh=AsyncMock(side_effect=OSError(MARKER)))
        self.hass.config_entries.async_forward_entry_setups = AsyncMock()
        with (
            patch.object(integration, "discover", AsyncMock(return_value=found)),
            patch.object(integration, "EufyTuyaDataUpdateCoordinator", return_value=coordinator),
            self.safe_logs(),
        ):
            self.assertTrue(await integration.async_setup_entry(self.hass, self.entry))
        devices = self.hass.data[integration.DOMAIN][MARKER][integration.CONF_DISCOVERED_DEVICES]
        self.assertEqual(devices, {f"{group}-{DEVICE_ID}": {integration.CONF_COORDINATOR: coordinator}})
        self.hass.config_entries.async_forward_entry_setups.assert_awaited_once()

    async def test_setup_logs_safely_and_reraises_original_error(self):
        failure = RuntimeError(MARKER)
        self.hass.async_add_executor_job.side_effect = failure
        with self.safe_logs(), self.assertRaises(RuntimeError) as raised:
            await self.integration.async_setup_entry(self.hass, self.entry)
        self.assertIs(raised.exception, failure)

    async def test_legacy_platform_errors(self):
        self.hass.async_add_executor_job.side_effect = [{"id": MARKER, "phone_code": MARKER}, []]
        self.hass.config_entries = Mock(spec=["async_forward_entry_setup", "async_forward_entry_unload"])
        self.hass.config_entries.async_forward_entry_setup.side_effect = ValueError(MARKER)
        self.hass.config_entries.async_forward_entry_unload = AsyncMock(side_effect=OSError(MARKER))
        with patch.object(self.integration, "discover", AsyncMock(return_value={})), self.safe_logs():
            self.assertTrue(await self.integration.async_setup_entry(self.hass, self.entry))
            self.assertFalse(await self.integration.async_unload_entry(self.hass, self.entry))

    async def test_config_flow_failure_returns_form_without_logging_credentials(self):
        flow = self.flow.EufyVacuumConfigFlow()
        flow.hass = self.hass
        flow.async_set_unique_id = AsyncMock()
        flow._abort_if_unique_id_configured = Mock()
        self.hass.async_add_executor_job.side_effect = ValueError(PASSWORD)
        with self.safe_logs():
            result = await flow.async_step_user({"username": EMAIL, "password": PASSWORD})
        self.assertEqual(result["step_id"], "user")

    def test_login_failure_omits_response_body_and_transport_error(self):
        client = self.clients.EufyHomeSession(EMAIL, PASSWORD)
        response = Mock(status_code=200, text=f"response-{MARKER}")
        response.json.return_value = {"error": MARKER}
        client.session.post.side_effect = [response, OSError(PASSWORD)]
        with self.assertRaises(Exception) as raised:
            client.login(EMAIL, PASSWORD)
        self.assertEqual(client.session.post.call_count, 2)
        self.assertIs(type(raised.exception), Exception)
        message = str(raised.exception)
        self.assert_redacted(message)
        self.assertIn("HTTP 200", message)
        self.assertIn("OSError", message)

    def test_missing_result_omits_response(self):
        client = self.clients.TuyaAPISession(MARKER, MARKER)
        client.session_id = MARKER
        client.get_signature = Mock(return_value=MARKER)
        client.session.post.return_value.json.return_value = {"token": MARKER}
        with self.assertRaises(Exception) as raised:
            client._request(MARKER, data={"uid": MARKER})
        self.assertIs(type(raised.exception), Exception)
        self.assert_redacted(str(raised.exception))
        self.assertIn("result", str(raised.exception))

    def make_device(self):
        with patch.object(self.tuya, "TuyaCipher"):
            return self.tuya.TuyaDevice(DEVICE_ID, HOST, local_key=MARKER)

    def make_packet(self, device):
        device.cipher.encrypt.return_value = b"mock"
        return self.tuya.Message(self.tuya.Message.GET_COMMAND, b"mock", encrypt_for=device).bytes()

    def test_device_and_message_strings(self):
        device = self.make_device()
        message = self.tuya.Message(self.tuya.Message.SET_COMMAND, {"devId": DEVICE_ID}, encrypt_for=device)
        self.assert_redacted(str(device))
        self.assert_redacted(str(message))

    def test_debug_representations_hide_payload_and_key(self):
        device = self.make_device()
        device.cipher.key = MARKER.encode()
        message = self.tuya.Message(self.tuya.Message.SET_COMMAND, {"dps": {"1": MARKER}})
        for obj in (device, message, [device, message]):
            with self.subTest(kind=type(obj).__name__):
                self.assert_redacted(repr(obj))

    def test_decode_errors_omit_payload_including_hex(self):
        device = self.make_device()
        packet = self.make_packet(device)
        for suffix in (b"\xff", b"{"):
            with self.subTest(suffix=suffix), self.safe_logs():
                device.cipher.decrypt.return_value = MARKER.encode() + suffix
                with self.assertRaises(self.tuya.MessageDecodeFailed):
                    self.tuya.Message.from_bytes(packet, device.cipher)

    async def test_device_state_and_send_failure(self):
        device = self.make_device()
        device._connected = True
        device.writer = Mock()
        device.writer.write.side_effect = OSError(MARKER)
        message = self.tuya.Message(self.tuya.Message.SET_COMMAND, {"dps": {"1": MARKER}})
        with self.safe_logs():
            await device.async_update_state(message, device)
            self.assertEqual(device.state, {"1": MARKER})
            with self.assertRaises(self.tuya.ConnectionException) as raised:
                await device._async_send(message, retries=0)
        self.assert_redacted(str(raised.exception))

    async def test_connect_timeout_and_disconnect(self):
        device = self.make_device()
        with patch.object(
            self.tuya.asyncio, "open_connection", side_effect=TimeoutError(MARKER)
        ), self.safe_logs():
            with self.assertRaises(self.tuya.ConnectionTimeoutException):
                await device.async_connect()
            await device.async_disconnect()

    async def test_receive_message_and_errors(self):
        device = self.make_device()
        packet = self.make_packet(device)
        device.reader = Mock(readuntil=AsyncMock(side_effect=[packet, b"bad", packet, OSError(MARKER)]))
        device.cipher.decrypt.side_effect = [
            json.dumps({"dps": {"1": MARKER}}).encode(),
            MARKER.encode(),
        ]
        # Close scheduled coroutines without starting a background reader.
        with patch.object(self.tuya, "asyncio") as scheduler:
            scheduler.ensure_future.side_effect = lambda coro: coro.close()
            for case in ("received", "invalid", "decode failed", "read failed"):
                with self.subTest(case=case), self.safe_logs():
                    await device._async_handle_message()
