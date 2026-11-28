"""Support for Audi Connect selects."""

from __future__ import annotations

from typing import Any

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import AudiRuntimeData
from .audi_entity import AudiEntity, entity_unique_id, should_create_entity
from .coordinator import AudiDataUpdateCoordinator
from .preheat import MODES, PREHEAT_BACKING_ATTR, PreheatManager

_ATTR_KEY = "preferred_charge_mode"
_PREHEAT_MODE_KEY = "preheat_mode"

# What set_charge_mode accepts. The car also reports availableChargeModes, but
# it comes back empty on at least one vehicle, so this is the fallback rather
# than the source of truth.
_FALLBACK_MODES = ["manual", "timer"]

# What the car sends when it has no answer rather than a mode. A live vehicle
# reported "invalid" while parked, so this is the normal resting state, not an
# error.
_NOT_A_MODE = frozenset({"invalid", "unsupported", "unknown", ""})


def _current_mode(vehicle: Any) -> str | None:
    value = getattr(vehicle, "preferred_charge_mode", None)
    if not isinstance(value, str) or value.lower() in _NOT_A_MODE:
        return None
    return value


def _options_for(vehicle: Any) -> list[str]:
    reported = getattr(vehicle, "available_charge_modes", None)
    usable = [
        m for m in reported or [] if isinstance(m, str) and m.lower() not in _NOT_A_MODE
    ]
    options = usable or list(_FALLBACK_MODES)
    # Home Assistant renders the entity as unknown when current_option is not in
    # options, so a mode the car reports but does not list has to be added
    # rather than merely passed through.
    current = _current_mode(vehicle)
    if current is not None and current not in options:
        options = [*options, current]
    return options


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    runtime_data: AudiRuntimeData = config_entry.runtime_data
    entities: list[SelectEntity] = [
        AudiChargeModeSelect(runtime_data.coordinator, config_vehicle.vehicle)
        for config_vehicle in runtime_data.account.config_vehicles
        if should_create_entity(
            hass, "select", "charge_mode", config_vehicle.vehicle, _ATTR_KEY
        )
    ]
    if (manager := runtime_data.preheat) is not None:
        entities.extend(
            AudiPreheatModeSelect(
                runtime_data.coordinator, config_vehicle.vehicle, manager
            )
            for config_vehicle in runtime_data.account.config_vehicles
            if should_create_entity(
                hass,
                "select",
                _PREHEAT_MODE_KEY,
                config_vehicle.vehicle,
                PREHEAT_BACKING_ATTR,
            )
        )
    async_add_entities(entities)


class AudiChargeModeSelect(AudiEntity, SelectEntity):
    """The charge mode the car is set to.

    Reads preferredChargeMode, not the chargeMode of the charge in progress:
    set_charge_mode writes the former, and the two disagree whenever a charge is
    running under a different mode than the one configured.
    """

    _backing_attr = _ATTR_KEY

    _attr_translation_key = "charge_mode"
    _attr_icon = "mdi:battery-clock"

    def __init__(
        self,
        coordinator: AudiDataUpdateCoordinator,
        vehicle: Any,
    ) -> None:
        super().__init__(coordinator, vehicle)
        self._attr_unique_id = entity_unique_id(vehicle, "select", "charge_mode")

    @property
    def options(self) -> list[str]:
        return _options_for(self._vehicle)

    @property
    def current_option(self) -> str | None:
        return _current_mode(self._vehicle)

    async def async_select_option(self, option: str) -> None:
        connection = self.coordinator.account.connection
        if not await connection.set_charge_mode(self._vehicle.vin, option):
            raise HomeAssistantError(
                f"Failed to set charge mode to {option}; see the log for details"
            )
        await self.coordinator.async_request_refresh()


class AudiPreheatModeSelect(AudiEntity, SelectEntity):
    """On which days the scheduled preheating runs."""

    _attr_translation_key = _PREHEAT_MODE_KEY
    _attr_icon = "mdi:calendar-clock"
    _attr_options = list(MODES)

    def __init__(
        self,
        coordinator: AudiDataUpdateCoordinator,
        vehicle: Any,
        manager: PreheatManager,
    ) -> None:
        super().__init__(coordinator, vehicle)
        self._manager = manager
        self._attr_unique_id = entity_unique_id(vehicle, "select", _PREHEAT_MODE_KEY)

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
    def current_option(self) -> str:
        return self._manager.schedule(self._vehicle.vin).mode

    async def async_select_option(self, option: str) -> None:
        self._manager.async_update(self._vehicle.vin, mode=option)


__all__ = ["AudiChargeModeSelect", "AudiPreheatModeSelect", "async_setup_entry"]
