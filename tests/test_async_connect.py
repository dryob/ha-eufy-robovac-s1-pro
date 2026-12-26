"""Offline tests for the Tuya stream connection, without loading Home Assistant."""

import asyncio
import importlib.util
import socket
from pathlib import Path
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch


SOURCE = Path(__file__).resolve().parents[1] / "custom_components/eufy_robovac_s1_pro/tuya.py"
spec = importlib.util.spec_from_file_location("tuya", SOURCE)
tuya = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tuya)


class TestAsyncConnect(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.object(tuya._LOGGER, "disabled", True))
        with patch.object(tuya, "TuyaCipher"):
            self.device = tuya.TuyaDevice("fixture", "device.invalid", local_key="x" * 16, port=1234)
        self.device._async_handle_message = AsyncMock()
        self.device._async_ping = AsyncMock()
        self.device.async_get = AsyncMock()

        self.socket = self.enterContext(patch.object(socket, "socket"))
        self.started = asyncio.Event()
        self.streams = asyncio.get_running_loop().create_future()

        async def open_streams(*args, **kwargs):
            self.started.set()
            return await self.streams

        self.open_connection = self.enterContext(
            patch.object(asyncio, "open_connection", side_effect=open_streams)
        )

    def assert_disconnected(self):
        self.assertFalse(self.device._connected)
        self.assertIsNone(self.device.writer)
        self.assertIsNone(getattr(self.device, "reader", None))
        self.device._async_handle_message.assert_not_called()
        self.device._async_ping.assert_not_called()
        self.device.async_get.assert_not_called()

    async def test_loop_progress_and_stream_ownership(self):
        reader = object()
        writer = Mock(spec=asyncio.StreamWriter)
        callback = Mock()
        async with asyncio.timeout(1):
            connect = asyncio.create_task(self.device.async_connect(callback))
            await self.started.wait()
            tick = asyncio.Event()
            asyncio.get_running_loop().call_soon(tick.set)
            await tick.wait()
            self.assertFalse(connect.done())
            self.assert_disconnected()
            self.streams.set_result((reader, writer))
            await connect

        await self.device.async_connect()
        await asyncio.sleep(0)
        self.assertFalse(self.socket.called, "Unexpected raw socket allocation")
        self.open_connection.assert_awaited_once_with(
            self.device.host, self.device.port, family=socket.AF_INET
        )
        self.assertTrue(self.device._connected)
        self.assertIs(self.device.reader, reader)
        self.assertIs(self.device.writer, writer)
        self.device._async_handle_message.assert_awaited_once_with()
        self.device._async_ping.assert_awaited_once_with()
        self.device.async_get.assert_awaited_once_with(callback)
        writer.close.assert_not_called()
        await self.device.async_disconnect()
        writer.close.assert_called_once_with()

    async def test_overlapping_calls_only_start_one_connection(self):
        async with asyncio.timeout(1):
            first = asyncio.create_task(self.device.async_connect())
            await self.started.wait()
            second = asyncio.create_task(self.device.async_connect())
            await asyncio.sleep(0)
            self.assertFalse(second.done())
            self.streams.set_result((object(), Mock()))
            await asyncio.gather(first, second)
        self.open_connection.assert_awaited_once()
        self.device._async_handle_message.assert_awaited_once()
        self.device._async_ping.assert_awaited_once()
        self.device.async_get.assert_awaited_once()

    async def test_device_timeout_cancels_pending_open(self):
        self.device.timeout = 0.01
        async with asyncio.timeout(1):
            with self.assertRaises(tuya.ConnectionTimeoutException) as caught:
                await self.device.async_connect()
        self.assertIsInstance(caught.exception.__cause__, TimeoutError)
        self.assertTrue(self.streams.cancelled())
        self.assert_disconnected()

    async def test_cancellation_stops_pending_open_and_allows_retry(self):
        async with asyncio.timeout(1):
            connect = asyncio.create_task(self.device.async_connect())
            await self.started.wait()
            connect.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await connect
        self.assertTrue(self.streams.cancelled())
        self.assert_disconnected()
        self.assertFalse(self.socket.called, "Unexpected raw socket allocation")

        writer = Mock(spec=asyncio.StreamWriter)
        self.open_connection.side_effect = None
        self.open_connection.return_value = (object(), writer)
        async with asyncio.timeout(1):
            await self.device.async_connect()
        await asyncio.sleep(0)
        self.assertIs(self.device.writer, writer)
        self.device.async_get.assert_awaited_once_with(None)
        await self.device.async_disconnect()
        writer.close.assert_called_once_with()

    async def test_socket_timeout_keeps_cause(self):
        error = socket.timeout()
        self.streams.set_exception(error)
        with self.assertRaises(tuya.ConnectionTimeoutException) as caught:
            await self.device.async_connect()
        self.assertIs(caught.exception.__cause__, error)
        self.assert_disconnected()

    async def test_other_connection_errors_propagate_without_setup(self):
        error = ConnectionRefusedError()
        self.streams.set_exception(error)
        with self.assertRaises(ConnectionRefusedError) as caught:
            await self.device.async_connect()
        self.assertIs(caught.exception, error)
        self.assert_disconnected()
        self.assertFalse(self.socket.called, "Unexpected raw socket allocation")
