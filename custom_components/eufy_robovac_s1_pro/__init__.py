"""
Quick and dirty module to support Eufy S1 Pro.
"""

import asyncio
import logging
from collections.abc import Mapping
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady

from .const import (
    CONF_COORDINATOR,
    CONF_DEVICE_ID,
    CONF_DISCOVERED_DEVICES,
    CONF_LOCAL_DEVICES,
    CONF_LOCAL_KEY,
    DOMAIN,
    PLATFORMS,
)
from .coordinators import EufyTuyaDataUpdateCoordinator
from .discovery import discover
from .eufy_local_id_grabber.clients import EufyHomeSession, TuyaAPISession
from .tuya import InvalidKey

logger = logging.getLogger(__name__)


def _stored_devices(entry: ConfigEntry) -> Mapping:
    """Read a per-home device map or a single stored device ID and key."""
    devices = entry.data.get(CONF_LOCAL_DEVICES)
    if isinstance(devices, Mapping) and devices:
        return devices
    device_id = entry.data.get(CONF_DEVICE_ID)
    local_key = entry.data.get(CONF_LOCAL_KEY)
    if isinstance(device_id, str) and device_id and local_key:
        return {device_id: {CONF_DEVICE_ID: device_id, CONF_LOCAL_KEY: local_key}}
    return {}


async def _async_cloud_devices(hass: HomeAssistant, entry: ConfigEntry) -> dict:
    """Fetch only the identifiers and local keys needed for subsequent LAN setups."""
    if not entry.data.get(CONF_EMAIL) or not entry.data.get(CONF_PASSWORD):
        raise ConfigEntryNotReady("Account information is required to retrieve local keys")

    devices = {}
    try:
        client = EufyHomeSession(entry.data[CONF_EMAIL], entry.data[CONF_PASSWORD])
        user_info = await hass.async_add_executor_job(client.get_user_info)
        tuya_session = TuyaAPISession(
            username=f'eh-{user_info["id"]}', country_code=user_info["phone_code"]
        )
        homes = await hass.async_add_executor_job(tuya_session.list_homes)
        for home in homes:
            group_id = home["groupId"]
            devices_for_home = await hass.async_add_executor_job(tuya_session.list_devices, group_id)
            for device in devices_for_home:
                device_id = device["devId"]
                devices[f"{group_id}-{device_id}"] = {
                    CONF_DEVICE_ID: device_id,
                    CONF_LOCAL_KEY: device.get("localKey"),
                }
    except OSError:
        raise ConfigEntryNotReady("Unable to retrieve local keys from the cloud") from None
    return devices


async def _async_match_devices(
    hass: HomeAssistant, devices: Mapping, detected: dict, matched: dict
) -> set[str]:
    """Set up LAN matches and return the IDs with missing or rejected keys."""
    needs_keys = set()
    for entity_id, device in devices.items():
        if not isinstance(device, Mapping) or not all(
            isinstance(device.get(field), str) and device[field]
            for field in (CONF_DEVICE_ID, CONF_LOCAL_KEY)
        ):
            needs_keys.add(entity_id)
            continue
        device_id = device[CONF_DEVICE_ID]
        discovered = detected.get(device_id)
        if not discovered or not discovered.get("ip"):
            continue

        try:
            coordinator = EufyTuyaDataUpdateCoordinator(
                hass,
                logger=logger,
                name=DOMAIN,
                update_interval=timedelta(seconds=30),
                host=discovered["ip"],
                device_id=device_id,
                local_key=device[CONF_LOCAL_KEY],
            )
        except (InvalidKey, ConfigEntryAuthFailed):
            needs_keys.add(entity_id)
            continue

        try:
            await coordinator.async_config_entry_first_refresh()
        except Exception as e:
            # Home Assistant can wrap a failed first refresh in ConfigEntryNotReady.
            if isinstance(e, (InvalidKey, ConfigEntryAuthFailed)) or isinstance(e.__cause__, InvalidKey):
                needs_keys.add(entity_id)
                continue
            logger.warning("Initial device refresh failed (%s)", type(e).__name__)

        # Keep successful coordinators if another device needs fresh keys.
        detected.pop(device_id)
        matched[entity_id] = {CONF_COORDINATOR: coordinator}
    return needs_keys


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Eufy Vacuum entities from a config entry."""
    matched_devices = {}
    try:
        cached = _stored_devices(entry)
        devices = cached or await _async_cloud_devices(hass, entry)
        detected = await discover()
        needs_keys = await _async_match_devices(hass, devices, detected, matched_devices)
        if cached and needs_keys:
            devices = await _async_cloud_devices(hass, entry)
            if not devices:
                raise ConfigEntryNotReady("No replacement local keys available")
            # A refresh for one home must not replace another home's working keys.
            devices.update({key: value for key, value in cached.items() if key not in needs_keys})
            needs_keys = await _async_match_devices(hass, devices, detected, matched_devices)
        if needs_keys:
            raise ConfigEntryNotReady("Unable to obtain usable local keys")
        if devices and devices != cached:
            hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_LOCAL_DEVICES: devices})
        if devices and not matched_devices:
            raise ConfigEntryNotReady("No matching devices found on the local network")
    except ConfigEntryNotReady:
        if not matched_devices:
            hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
            raise
        logger.warning("Unable to refresh local keys for some devices")
    except Exception as e:
        logger.error("Eufy device setup failed (%s)", type(e).__name__)
        raise

    domain_data = hass.data.setdefault(DOMAIN, {})
    entry_data = domain_data.setdefault(entry.entry_id, {})
    entry_data[CONF_DISCOVERED_DEVICES] = matched_devices

    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except AttributeError:
        # Fallback for single platform setup
        for platform in PLATFORMS:
            try:
                hass.async_create_task(
                    hass.config_entries.async_forward_entry_setup(entry, platform)
                )
            except Exception as e:
                logger.error("Platform setup failed (%s)", type(e).__name__)

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    # Try multiple unload methods for compatibility
    try:
        # For newer Home Assistant versions
        unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    except AttributeError:
        # Fallback for older versions
        try:
            unload_ok = all(
                await asyncio.gather(
                    *[
                        hass.config_entries.async_forward_entry_unload(entry, platform)
                        for platform in PLATFORMS
                    ]
                )
            )
        except Exception as e:
            logger.error("Platform unload failed (%s)", type(e).__name__)
            unload_ok = False
    
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    
    return unload_ok
