from functools import partial

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import MAINTENANCE_ITEMS, RobovacDPs
from .coordinators import EufyTuyaDataUpdateCoordinator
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
        {
            (RobovacDPs.ROBOVAC_REPLACE_DPS_ID_115, item.status_dp): partial(
                MaintenanceResetButton,
                name=item.name,
                icon=item.icon,
                dp_value_to_set=item.reset_dp_value,
            )
            for item in MAINTENANCE_ITEMS
        },
    )


class MaintenanceResetButton(CoordinatorTuyaDeviceUniqueIDMixin, CoordinatorEntity, ButtonEntity):
    _attr_entity_category = EntityCategory.CONFIG

    maintenance_item_name: str
    dp_value_to_set: str

    def __init__(
        self,
        name: str,
        icon: str,
        dp_value_to_set,
        coordinator: EufyTuyaDataUpdateCoordinator,
    ) -> None:
        self.maintenance_item_name = name
        self._attr_icon = icon
        self.dp_value_to_set = dp_value_to_set

        super().__init__(coordinator=coordinator)

    @property
    def name(self) -> str:
        return f"{self.maintenance_item_name} reset"

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return self.coordinator.data is not None and RobovacDPs.ROBOVAC_REPLACE_DPS_ID_115 in self.coordinator.data

    async def async_press(self) -> None:
        await self.coordinator.tuya_client.async_set({RobovacDPs.ROBOVAC_REPLACE_DPS_ID_115: self.dp_value_to_set})
