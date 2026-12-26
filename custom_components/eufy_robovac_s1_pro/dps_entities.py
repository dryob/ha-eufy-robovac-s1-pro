"""Discover optional entities as their required DPS arrive."""

from collections.abc import Callable
from functools import partial

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_COORDINATOR, CONF_DISCOVERED_DEVICES, DOMAIN, RobovacDPs
from .coordinators import EufyTuyaDataUpdateCoordinator

_EntityFactories = dict[tuple[RobovacDPs, ...], Callable[..., CoordinatorEntity]]


@callback
def _discover(
    coordinator: EufyTuyaDataUpdateCoordinator,
    pending: _EntityFactories,
    add_entities: Callable[[list[CoordinatorEntity]], None],
) -> None:
    data = coordinator.data
    if not pending or not data:
        return

    entities = []
    for required, factory in list(pending.items()):
        if all(dp in data for dp in required):
            entities.append(factory(coordinator=coordinator))
            del pending[required]
    if entities:
        add_entities(entities)


@callback
def async_setup_dps_entities(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_devices: AddEntitiesCallback,
    factories: _EntityFactories,
) -> None:
    """Batch initial entities and watch each device for its remaining DPS."""
    devices = hass.data[DOMAIN][config_entry.entry_id][CONF_DISCOVERED_DEVICES]
    initial: list[CoordinatorEntity] = []
    for props in devices.values():
        coordinator = props[CONF_COORDINATOR]
        pending = factories.copy()
        _discover(coordinator, pending, initial.extend)
        if pending:
            listener = partial(_discover, coordinator, pending, async_add_devices)
            config_entry.async_on_unload(coordinator.async_add_listener(listener))

    if initial:
        async_add_devices(initial)
