"""The departure time of the scheduled preheating."""

from __future__ import annotations

from datetime import time
from typing import Any

from homeassistant.components.time import TimeEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import AudiRuntimeData
from .audi_entity import AudiEntity, entity_unique_id, should_create_entity
from .coordinator import AudiDataUpdateCoordinator
from .preheat import PREHEAT_BACKING_ATTR, PreheatManager

_KEY = "preheat_departure"


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    runtime_data: AudiRuntimeData = config_entry.runtime_data
    manager = runtime_data.preheat
    if manager is None:
        return
    async_add_entities(
        AudiPreheatDepartureTime(
            runtime_data.coordinator, config_vehicle.vehicle, manager
        )
        for config_vehicle in runtime_data.account.config_vehicles
        if should_create_entity(
            hass, "time", _KEY, config_vehicle.vehicle, PREHEAT_BACKING_ATTR
        )
    )


class AudiPreheatDepartureTime(AudiEntity, TimeEntity):
    """When the car should be warm. Climatisation starts a little earlier."""

    _attr_translation_key = _KEY
    _attr_icon = "mdi:clock-start"

    def __init__(
        self,
        coordinator: AudiDataUpdateCoordinator,
        vehicle: Any,
        manager: PreheatManager,
    ) -> None:
        super().__init__(coordinator, vehicle)
        self._manager = manager
        self._attr_unique_id = entity_unique_id(vehicle, "time", _KEY)

    @property
    def available(self) -> bool:
        """A setting kept in Home Assistant: it does not depend on the last poll."""
        return True

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            self._manager.async_add_listener(
                self._vehicle.vin, self.async_write_ha_state
            )
        )

    @property
    def native_value(self) -> time:
        return self._manager.schedule(self._vehicle.vin).departure

    async def async_set_value(self, value: time) -> None:
        self._manager.async_update(
            self._vehicle.vin, departure=value.replace(second=0, microsecond=0)
        )


__all__ = ["AudiPreheatDepartureTime", "async_setup_entry"]
