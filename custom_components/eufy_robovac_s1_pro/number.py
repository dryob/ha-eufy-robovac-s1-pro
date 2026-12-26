from homeassistant.components.number import NumberEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import RobovacDPs
from .dps_entities import async_setup_dps_entities
from .mixins import CoordinatorTuyaDeviceUniqueIDMixin


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_devices: AddEntitiesCallback,
) -> None:
    async_setup_dps_entities(
        hass,
        config_entry,
        async_add_devices,
        {(RobovacDPs.ROBOVAC_LOUDNESS_DPS_ID_111,): VolumeNumberInput},
    )


class VolumeNumberInput(CoordinatorTuyaDeviceUniqueIDMixin, CoordinatorEntity, NumberEntity):
    _attr_name = "Volume"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = "slider"
    _attr_native_step = 1
    _attr_native_min_value = 0
    _attr_native_max_value = 10

    @property
    def icon(self) -> str | None:
        value = self.native_value
        if value is not None:
            if value == 0:
                return "mdi:volume-off"
            elif value < 4:
                return "mdi:volume-low"
            elif value < 7:
                return "mdi:volume-medium"
            else:
                return "mdi:volume-high"
        return "mdi:volume-medium"

    @property
    def native_value(self) -> float | None:
        if self.coordinator.data:
            value = self.coordinator.data.get(RobovacDPs.ROBOVAC_LOUDNESS_DPS_ID_111)
            if value is not None:
                try:
                    return float(value)
                except (ValueError, TypeError):
                    return None
        return None

    async def async_set_native_value(self, value: float) -> None:
        value = round(value)
        await self.coordinator.tuya_client.async_set({RobovacDPs.ROBOVAC_LOUDNESS_DPS_ID_111: value})
