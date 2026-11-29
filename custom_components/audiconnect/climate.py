"""Support for Audi Connect climate entities."""

from __future__ import annotations

import contextlib
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util

from . import AudiRuntimeData
from .audi_entity import (
    AudiEntity,
    command_failed,
    entity_unique_id,
    should_create_entity,
)
from .coordinator import AudiDataUpdateCoordinator

_ATTR_KEY = "climatisation_state"
# services.yaml bounds the temp_c field the same way.
_MIN_TEMP_C = 15
_MAX_TEMP_C = 30
_DEFAULT_TEMP_C = 21.0
# How long a temperature the car accepted is shown before the car reports it
# back. Past that the entity shows what the car says again: a value the car
# never took must not stay on screen as if it had.
_REQUESTED_TARGET_MAX_AGE = timedelta(minutes=30)
# What the car reports when climatisation is doing nothing. Anything else is a
# running mode, so unknown modes read as on rather than silently as off.
_INACTIVE_STATES = frozenset({"off", "invalid", "unsupported", "error", ""})

_ACTIONS = {
    "heating": HVACAction.HEATING,
    "cooling": HVACAction.COOLING,
    "ventilation": HVACAction.FAN,
}


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    runtime_data: AudiRuntimeData = config_entry.runtime_data
    async_add_entities(
        AudiClimate(runtime_data.coordinator, config_vehicle.vehicle)
        for config_vehicle in runtime_data.account.config_vehicles
        if should_create_entity(
            hass, "climate", "climatisation", config_vehicle.vehicle, _ATTR_KEY
        )
    )


class AudiClimate(AudiEntity, ClimateEntity, RestoreEntity):
    """Climatisation as a climate entity.

    Everything comes from the vehicle, including the target temperature, which
    the car reports in climatisationSettings. The locally held value is only a
    fallback for a car that does not report one, and for the moment between
    asking for a change and the car confirming it.

    A new target is written to the car's stored settings, so it is what the next
    start uses, whoever sends it: this entity, the scheduled preheat or the
    myAudi app. Before 3.0.3 the value was only kept here while the car's own
    reading was shown and sent, so a change made while the car was off went
    nowhere and the entity snapped back to what the car had.
    """

    _backing_attr = _ATTR_KEY
    _attr_translation_key = "climatisation"
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.HEAT_COOL]
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )
    # HA 2026.11+: native temperature unit. Keep the legacy shorthand for
    # older HA releases; HA 2026.11 prefers the native attribute and does not
    # warn when both are provided.
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    # The api_level 1 payload truncates the target to a whole number
    # (int(temp_c)), so a half-degree step would advertise a precision the car
    # never receives. api_level 0 keeps the fraction, but the step has to hold
    # for both.
    _attr_target_temperature_step = 1.0
    _attr_min_temp = _MIN_TEMP_C
    _attr_max_temp = _MAX_TEMP_C

    def __init__(
        self,
        coordinator: AudiDataUpdateCoordinator,
        vehicle: Any,
    ) -> None:
        super().__init__(coordinator, vehicle)
        self._attr_unique_id = entity_unique_id(vehicle, "climate", "climatisation")
        self._attr_native_target_temperature = _DEFAULT_TEMP_C
        # Set while a target the car accepted has not been reported back yet.
        self._requested_at: datetime | None = None
        self._reported_at_request: float | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._restore_target_temperature(await self.async_get_last_state())

    def _restore_target_temperature(self, last_state: Any) -> None:
        """Take the target back from the last recorded state, if there is one."""
        if last_state is None:
            return
        if (last := last_state.attributes.get(ATTR_TEMPERATURE)) is None:
            return
        # A recorded "unknown" must not wedge the entity on restart.
        with contextlib.suppress(TypeError, ValueError):
            self._attr_native_target_temperature = float(last)

    @property
    def _state(self) -> str:
        value = getattr(self._vehicle, _ATTR_KEY, None)
        return value.lower() if isinstance(value, str) else ""

    @property
    def _is_running(self) -> bool:
        return self._state not in _INACTIVE_STATES

    def _reported_target(self) -> float | None:
        reported = getattr(self._vehicle, "climatisation_target_temperature", None)
        if isinstance(reported, bool) or not isinstance(reported, (int, float)):
            return None
        return float(reported)

    def _awaiting_report(self) -> bool:
        """Whether a target the car accepted is still to be reported back."""
        if self._requested_at is None:
            return False
        if dt_util.utcnow() - self._requested_at > _REQUESTED_TARGET_MAX_AGE:
            self._requested_at = None
            self._reported_at_request = None
            return False
        return True

    @callback
    def _handle_coordinator_update(self) -> None:
        # Stop holding the requested value as soon as the car reports anything
        # other than what it said before the write, whether or not it matches
        # what was asked for: a change made in the myAudi app must show too.
        if (
            self._requested_at is not None
            and self._reported_target() != self._reported_at_request
        ):
            self._requested_at = None
            self._reported_at_request = None
        super()._handle_coordinator_update()

    @property
    def native_target_temperature(self) -> float | None:
        """What the car reports, or what it has just been asked to take."""
        if self._awaiting_report():
            return self._attr_native_target_temperature
        reported = self._reported_target()
        if reported is not None:
            return reported
        return self._attr_native_target_temperature

    @property
    def target_temperature(self) -> float | None:
        """Compatibility for Home Assistant releases older than 2026.11."""
        return self.native_target_temperature

    @property
    def hvac_mode(self) -> HVACMode:
        return HVACMode.HEAT_COOL if self._is_running else HVACMode.OFF

    @property
    def hvac_action(self) -> HVACAction:
        if not self._is_running:
            return HVACAction.OFF
        # A running mode the map does not name is still running; IDLE would read
        # as "on but doing nothing", which is the wrong thing to claim.
        return _ACTIONS.get(self._state, HVACAction.HEATING)

    # current_temperature is deliberately absent: the car reports outdoor
    # temperature, not cabin temperature, and showing the outside reading as the
    # climate entity's current temperature would misstate what it measures.
    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "climatisation_state": getattr(self._vehicle, _ATTR_KEY, None),
            "window_heating_enabled": getattr(
                self._vehicle, "climatisation_window_heating_enabled", None
            ),
            "climatisation_at_unlock": getattr(
                self._vehicle, "climatisation_at_unlock", None
            ),
            "remaining_climatisation_time": getattr(
                self._vehicle, "remaining_climatisation_time", None
            ),
        }

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        if hvac_mode == HVACMode.OFF:
            await self.async_turn_off()
        else:
            await self.async_turn_on()

    async def async_turn_on(self) -> None:
        connection = self.coordinator.account.connection
        # Only temp_c is sent: the service prefers temp_f when both are given,
        # so passing a converted Fahrenheit value would quantise the 0.5 step.
        if not await connection.start_climate_control(
            self._vehicle.vin, temp_c=self.native_target_temperature
        ):
            raise command_failed(connection, self._vehicle.vin, "start climatisation")
        await self.coordinator.async_request_refresh()

    async def async_turn_off(self) -> None:
        connection = self.coordinator.account.connection
        if not await connection.set_vehicle_climatisation(self._vehicle.vin, False):
            raise command_failed(connection, self._vehicle.vin, "stop climatisation")
        await self.coordinator.async_request_refresh()

    async def async_set_temperature(self, **kwargs: Any) -> None:
        if (temperature := kwargs.get(ATTR_TEMPERATURE)) is None:
            return
        target = float(temperature)
        connection = self.coordinator.account.connection
        vin = self._vehicle.vin
        if self._is_running:
            # Already running: the start is what carries a temperature to a
            # climatisation in progress, and it stores it in the car as well.
            sent = await connection.start_climate_control(vin, temp_c=target)
        elif self._reported_target() is None:
            # A car that reports no settings has nowhere to store one. The value
            # is kept here and goes out with the next start, as before.
            self._attr_native_target_temperature = target
            self.async_write_ha_state()
            return
        else:
            # Off: store it in the car and start nothing.
            sent = await connection.set_climatisation_target_temperature(vin, target)
        if not sent:
            raise command_failed(connection, vin, "set the target temperature")
        self._reported_at_request = self._reported_target()
        self._requested_at = dt_util.utcnow()
        self._attr_native_target_temperature = target
        self.async_write_ha_state()
        await self.coordinator.async_request_refresh()


__all__ = ["AudiClimate", "async_setup_entry"]
