"""
Quick and dirty module to support Eufy S1 Pro.
"""

import asyncio
import logging
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady

from .const import CONF_COORDINATOR, CONF_DISCOVERED_DEVICES, DOMAIN, PLATFORMS
from .coordinators import EufyTuyaDataUpdateCoordinator
from .discovery import discover
from .eufy_local_id_grabber.clients import EufyHomeSession, TuyaAPISession

logger = logging.getLogger(__name__)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """
    Set up Eufy Vacuum entities from a config entry.
    """

    username = entry.data[CONF_EMAIL]
    password = entry.data[CONF_PASSWORD]

    client = EufyHomeSession(username, password)

    try:
        user_info = await hass.async_add_executor_job(client.get_user_info)
        logger.debug("Retrieved Eufy user information")

        tuya_session = TuyaAPISession(username=f'eh-{user_info["id"]}', country_code=user_info["phone_code"])

        homes = await hass.async_add_executor_job(tuya_session.list_homes)
        logger.debug("Retrieved Tuya homes")

        detected_devices = await discover()
        logger.debug("Local device discovery completed")

        has_candidates = False
        matched_devices = {}
        for home in homes:
            devices_for_home = await hass.async_add_executor_job(tuya_session.list_devices, home["groupId"])

            for device in devices_for_home:
                device_id = device["devId"]
                local_key = device["localKey"]
                has_candidates = True
                logger.debug("Checking for a local device match")

                # Fix KeyError: use pop with default value None
                discovered_device = detected_devices.pop(device_id, None)
                if discovered_device:
                    device_ip = discovered_device["ip"]

                    logger.debug("Found a matching local device")

                    hass_entity_id = f'{home["groupId"]}-{device["devId"]}'

                    coordinator = EufyTuyaDataUpdateCoordinator(
                        hass,
                        logger=logger,
                        name=DOMAIN,
                        update_interval=timedelta(seconds=30),
                        host=device_ip,
                        device_id=device_id,
                        local_key=local_key,
                    )

                    # Try to get initial data, but don't fail if it doesn't work
                    try:
                        await coordinator.async_config_entry_first_refresh()
                    except Exception as e:
                        logger.warning("Initial device refresh failed (%s)", type(e).__name__)
                        # Still add the device, it might come online later

                    matched_devices[hass_entity_id] = {CONF_COORDINATOR: coordinator}
                else:
                    logger.warning("No matching device found on the local network")

    except Exception as e:
        logger.error("Eufy device setup failed (%s)", type(e).__name__)
        raise
    else:
        if has_candidates and not matched_devices:
            hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
            raise ConfigEntryNotReady("No matching devices found on the local network")

        domain_data = hass.data.setdefault(DOMAIN, {})
        entry_data = domain_data.setdefault(entry.entry_id, {})
        entry_data[CONF_DISCOVERED_DEVICES] = matched_devices

        # Forward the setup to each platform - use the correct method
        # Try the newer API first, then fallback to older methods
        try:
            # For Home Assistant 2023.8+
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
                    # Continue with other platforms even if one fails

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
