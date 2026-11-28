"""Support for Audi Connect switches."""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from homeassistant.components.switch import (
    SwitchEntity,
    SwitchEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import AudiRuntimeData
from .audi_entity import (
    AudiEntity,
    command_failed,
    entity_unique_id,
    should_create_entity,
)
from .coordinator import AudiDataUpdateCoordinator
from .preheat import PREHEAT_BACKING_ATTR, PREHEAT_LEAD, PreheatManager

# How long a window-heating command is believed when the car reports nothing
# to check it against. The heating switches itself off well within this.
WINDOW_HEATING_ASSUME_FOR = timedelta(minutes=30)
_WINDOW_HEATING_KEY = "window_heating_active"
_PREHEAT_KEY = "scheduled_preheat"


@dataclass(frozen=True, kw_only=True)
class AudiSwitchEntityDescription(SwitchEntityDescription):
    """Describes an Audi switch entity."""

    attr_key: str
    turn_on_fn: Callable[[Any, str], Coroutine[Any, Any, bool]]
    turn_off_fn: Callable[[Any, str], Coroutine[Any, Any, bool]]
    value_fn: Callable[[Any], bool] = bool


# Climatisation settings the car stores and reports back. Writable through
# PUT climatisation/settings without starting climatisation, unlike the myAudi
# app, which only offers them while starting the air conditioning.
_CLIMATISATION_SETTINGS: tuple[tuple[str, str, str, str], ...] = (
    (
        "climatisation_window_heating",
        "climatisation_window_heating_enabled",
        "windowHeatingEnabled",
        "Window heating",
    ),
    (
        "climatisation_at_unlock",
        "climatisation_at_unlock",
        "climatizationAtUnlock",
        "Climatisation at unlock",
    ),
    (
        "climatisation_zone_front_left",
        "climatisation_zone_front_left",
        "zoneFrontLeftEnabled",
        "Climatisation zone front left",
    ),
    (
        "climatisation_zone_front_right",
        "climatisation_zone_front_right",
        "zoneFrontRightEnabled",
        "Climatisation zone front right",
    ),
    (
        "climatisation_zone_rear_left",
        "climatisation_zone_rear_left",
        "zoneRearLeftEnabled",
        "Climatisation zone rear left",
    ),
    (
        "climatisation_zone_rear_right",
        "climatisation_zone_rear_right",
        "zoneRearRightEnabled",
        "Climatisation zone rear right",
    ),
)


def _setting_switch(key, attr_key, field, name) -> AudiSwitchEntityDescription:
    return AudiSwitchEntityDescription(
        key=key,
        attr_key=attr_key,
        name=name,
        icon="mdi:car-seat-heater" if "zone" in key else "mdi:car-defrost-front",
        entity_category=EntityCategory.CONFIG,
        turn_on_fn=lambda conn, vin, f=field: conn.set_climatisation_setting(
            vin, f, True
        ),
        turn_off_fn=lambda conn, vin, f=field: conn.set_climatisation_setting(
            vin, f, False
        ),
    )


SWITCH_DESCRIPTIONS: tuple[AudiSwitchEntityDescription, ...] = (
    AudiSwitchEntityDescription(
        key="preheater_active",
        attr_key="preheater_active",
        name="Preheater",
        icon="mdi:radiator",
        turn_on_fn=lambda conn, vin: conn.set_vehicle_pre_heater(vin, True),
        turn_off_fn=lambda conn, vin: conn.set_vehicle_pre_heater(vin, False),
    ),
    *(_setting_switch(*row) for row in _CLIMATISATION_SETTINGS),
)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    runtime_data: AudiRuntimeData = config_entry.runtime_data
    entities: list[SwitchEntity] = [
        AudiSwitch(runtime_data.coordinator, description, vehicle)
        for config_vehicle in runtime_data.account.config_vehicles
        for description in SWITCH_DESCRIPTIONS
        if should_create_entity(
            hass,
            "switch",
            description.key,
            vehicle := config_vehicle.vehicle,
            description.attr_key,
        )
    ]
    entities.extend(
        AudiWindowHeatingSwitch(runtime_data.coordinator, vehicle)
        for config_vehicle in runtime_data.account.config_vehicles
        if should_create_entity(
            hass,
            "switch",
            _WINDOW_HEATING_KEY,
            vehicle := config_vehicle.vehicle,
            _WINDOW_HEATING_KEY,
        )
    )
    if (manager := runtime_data.preheat) is not None:
        entities.extend(
            AudiScheduledPreheatSwitch(runtime_data.coordinator, vehicle, manager)
            for config_vehicle in runtime_data.account.config_vehicles
            if should_create_entity(
                hass,
                "switch",
                _PREHEAT_KEY,
                vehicle := config_vehicle.vehicle,
                PREHEAT_BACKING_ATTR,
            )
        )
    async_add_entities(entities)


class AudiSwitch(AudiEntity, SwitchEntity):
    """Representation of an Audi switch."""

    entity_description: AudiSwitchEntityDescription

    def __init__(
        self,
        coordinator: AudiDataUpdateCoordinator,
        description: AudiSwitchEntityDescription,
        vehicle: Any,
    ) -> None:
        super().__init__(coordinator, vehicle)
        self.entity_description = description
        self._attr_translation_key = description.key
        self._attr_unique_id = entity_unique_id(vehicle, "switch", description.key)
        self._assumed: bool | None = None
        self._reported_at_write: bool | None = None

    def _reported(self) -> bool:
        value = getattr(self._vehicle, self.entity_description.attr_key, None)
        return self.entity_description.value_fn(value)

    @property
    def is_on(self) -> bool:
        if self._assumed is not None:
            return self._assumed
        return self._reported()

    @callback
    def _handle_coordinator_update(self) -> None:
        # Stop assuming as soon as the car reports anything OTHER than what it
        # said before the write, whether or not that matches what was asked for.
        # Waiting for it to match our own value instead would mask a change made
        # elsewhere (the myAudi app), leaving the entity stuck on a stale guess.
        if self._assumed is not None and self._reported() != self._reported_at_write:
            self._assumed = None
            self._reported_at_write = None
        super()._handle_coordinator_update()

    async def _run(
        self, fn: Callable[[Any, str], Coroutine[Any, Any, bool]], target: bool
    ) -> None:
        connection = self.coordinator.account.connection
        if not await fn(connection, self._vehicle.vin):
            raise HomeAssistantError(
                f"Failed to switch {self.entity_description.key}; "
                "see the log for details"
            )
        # The car acknowledges the write before it reports the new value, so the
        # refresh below usually re-reads the old one and the switch snaps back to
        # its previous position until the next poll: 15 minutes by default, which
        # reads as the command having failed. Found on a live vehicle, where the
        # car and the myAudi app both showed window heating enabled while the
        # entity still showed off.
        self._reported_at_write = self._reported()
        self._assumed = target
        self.async_write_ha_state()
        await self.coordinator.async_request_refresh()

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._run(self.entity_description.turn_on_fn, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._run(self.entity_description.turn_off_fn, False)


class AudiWindowHeatingSwitch(AudiEntity, SwitchEntity):
    """The window heating itself: on means the glass is being heated now.

    Not the "Window heating" setting above, which only says whether the heating
    comes on together with climatisation and stays on for as long as the user
    leaves it. Reading that one as a state is how a parked car came to look as
    if it had been defrosting all afternoon.

    The car reports the real state per window. When it reports nothing usable
    ("invalid"), the last command is shown for a while and the entity says so
    through assumed_state, instead of claiming a reading it does not have.
    """

    _attr_translation_key = _WINDOW_HEATING_KEY
    _attr_icon = "mdi:car-defrost-front"

    def __init__(
        self,
        coordinator: AudiDataUpdateCoordinator,
        vehicle: Any,
    ) -> None:
        super().__init__(coordinator, vehicle)
        self._attr_unique_id = entity_unique_id(vehicle, "switch", _WINDOW_HEATING_KEY)
        self._assumed: bool | None = None
        self._assumed_at: datetime | None = None
        self._reported_at_write: bool | None = None

    @property
    def available(self) -> bool:
        # Available whenever the polling is: a car that answers "invalid" can
        # still be told to start, and that is when the switch is wanted.
        return self.coordinator.last_update_success

    def _reported(self) -> bool | None:
        return getattr(self._vehicle, _WINDOW_HEATING_KEY, None)

    def _assumption_expired(self) -> bool:
        return (
            self._assumed_at is None
            or datetime.now(UTC) - self._assumed_at > WINDOW_HEATING_ASSUME_FOR
        )

    def _drop_assumption(self) -> None:
        self._assumed = None
        self._assumed_at = None
        self._reported_at_write = None

    @property
    def is_on(self) -> bool | None:
        if self._assumed is not None and not self._assumption_expired():
            return self._assumed
        return self._reported()

    @property
    def assumed_state(self) -> bool:
        return self._reported() is None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        by_location = getattr(self._vehicle, "window_heating_by_location", None)
        return dict(by_location) if isinstance(by_location, dict) else None

    @callback
    def _handle_coordinator_update(self) -> None:
        if self._assumed is not None:
            reported = self._reported()
            # Same rule as the settings above: stop assuming when the car says
            # something other than what it said before the command, or when
            # the assumption has simply grown too old to stand on.
            if self._assumption_expired() or (
                reported is not None and reported != self._reported_at_write
            ):
                self._drop_assumption()
        super()._handle_coordinator_update()

    async def _send(self, activate: bool) -> None:
        connection = self.coordinator.account.connection
        if not await connection.set_vehicle_window_heating(self._vehicle.vin, activate):
            raise command_failed(
                connection,
                self._vehicle.vin,
                "start window heating" if activate else "stop window heating",
            )
        self._reported_at_write = self._reported()
        self._assumed = activate
        self._assumed_at = datetime.now(UTC)
        self.async_write_ha_state()
        await self.coordinator.async_request_refresh()

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._send(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._send(False)


class AudiScheduledPreheatSwitch(AudiEntity, SwitchEntity):
    """Arms the scheduled preheating.

    On: climatisation starts a little before the departure time, on the days
    the repetition allows. With "once", it switches itself off after the run.
    """

    _attr_translation_key = _PREHEAT_KEY
    _attr_icon = "mdi:car-clock"

    def __init__(
        self,
        coordinator: AudiDataUpdateCoordinator,
        vehicle: Any,
        manager: PreheatManager,
    ) -> None:
        super().__init__(coordinator, vehicle)
        self._manager = manager
        self._attr_unique_id = entity_unique_id(vehicle, "switch", _PREHEAT_KEY)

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
    def is_on(self) -> bool:
        return self._manager.schedule(self._vehicle.vin).armed

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        schedule = self._manager.schedule(self._vehicle.vin)
        next_start = self._manager.next_start(self._vehicle.vin)
        return {
            "next_start": next_start.isoformat() if next_start else None,
            "lead_minutes": int(PREHEAT_LEAD.total_seconds() // 60),
            "last_run": schedule.last_run,
            "last_result": schedule.last_result,
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._manager.async_update(self._vehicle.vin, armed=True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._manager.async_update(self._vehicle.vin, armed=False)


__all__ = ["AudiSwitch", "AudiWindowHeatingSwitch", "async_setup_entry"]
