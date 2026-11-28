"""Support for Audi Connect binary sensors."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import AudiRuntimeData
from .audi_entity import AudiEntity, entity_unique_id, should_create_entity
from .coordinator import AudiDataUpdateCoordinator


@dataclass(frozen=True, kw_only=True)
class AudiBinarySensorEntityDescription(BinarySensorEntityDescription):
    """Describes an Audi binary sensor entity."""

    attr_key: str
    extra_attrs_fn: Callable[[Any], dict[str, Any]] | None = None


def _warning_light_attrs(vehicle: Any) -> dict[str, Any]:
    lights = getattr(vehicle, "warning_lights", None) or []
    return {
        "count": len(lights),
        "messages": [light.get("text") for light in lights if light.get("text")],
        "lights": lights,
    }


def _remote_access_attrs(vehicle: Any) -> dict[str, Any]:
    """Which of the reasons applies, since the state only says that one does."""
    attrs = {
        "online": getattr(vehicle, "vehicle_online", None),
        "daily_power_budget_available": getattr(
            vehicle, "daily_power_budget_available", None
        ),
        "daily_power_budget_warning": getattr(
            vehicle, "daily_power_budget_warning", None
        ),
        "low_12v_battery": getattr(vehicle, "low_12v_battery", None),
        "battery_power_level": getattr(vehicle, "battery_power_level", None),
        "lv_battery_support": getattr(vehicle, "lv_battery_support", None),
    }
    return {k: v for k, v in attrs.items() if v is not None}


BINARY_SENSOR_DESCRIPTIONS: tuple[AudiBinarySensorEntityDescription, ...] = (
    AudiBinarySensorEntityDescription(
        key="plug_state",
        attr_key="plug_state",
        name="Plug state",
        icon="mdi:ev-plug-type1",
        device_class=BinarySensorDeviceClass.PLUG,
    ),
    AudiBinarySensorEntityDescription(
        key="plug_lock_state",
        attr_key="plug_lock_state",
        name="Plug Lock state",
        icon="mdi:ev-plug-type1",
        device_class=BinarySensorDeviceClass.LOCK,
    ),
    AudiBinarySensorEntityDescription(
        key="glass_surface_heating",
        attr_key="glass_surface_heating",
        name="Glass Surface Heating",
        icon="mdi:car-defrost-front",
        device_class=BinarySensorDeviceClass.RUNNING,
    ),
    AudiBinarySensorEntityDescription(
        key="sun_roof",
        attr_key="sun_roof",
        name="Sun roof",
        device_class=BinarySensorDeviceClass.WINDOW,
    ),
    AudiBinarySensorEntityDescription(
        key="roof_cover",
        attr_key="roof_cover",
        name="Roof Cover",
        device_class=BinarySensorDeviceClass.WINDOW,
    ),
    AudiBinarySensorEntityDescription(
        key="parking_light",
        attr_key="parking_light",
        name="Parking light",
        device_class=BinarySensorDeviceClass.SAFETY,
        icon="mdi:lightbulb",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    AudiBinarySensorEntityDescription(
        key="any_window_open",
        attr_key="any_window_open",
        name="Windows",
        device_class=BinarySensorDeviceClass.WINDOW,
    ),
    AudiBinarySensorEntityDescription(
        key="any_door_unlocked",
        attr_key="any_door_unlocked",
        name="Doors lock",
        device_class=BinarySensorDeviceClass.LOCK,
    ),
    AudiBinarySensorEntityDescription(
        key="any_door_open",
        attr_key="any_door_open",
        name="Doors",
        device_class=BinarySensorDeviceClass.DOOR,
    ),
    AudiBinarySensorEntityDescription(
        key="trunk_unlocked",
        attr_key="trunk_unlocked",
        name="Trunk lock",
        device_class=BinarySensorDeviceClass.LOCK,
    ),
    AudiBinarySensorEntityDescription(
        key="trunk_open",
        attr_key="trunk_open",
        name="Trunk",
        device_class=BinarySensorDeviceClass.DOOR,
    ),
    AudiBinarySensorEntityDescription(
        key="hood_open",
        attr_key="hood_open",
        name="Hood",
        device_class=BinarySensorDeviceClass.DOOR,
    ),
    AudiBinarySensorEntityDescription(
        key="left_front_door_open",
        attr_key="left_front_door_open",
        name="Left front door",
        device_class=BinarySensorDeviceClass.DOOR,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    AudiBinarySensorEntityDescription(
        key="right_front_door_open",
        attr_key="right_front_door_open",
        name="Right front door",
        device_class=BinarySensorDeviceClass.DOOR,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    AudiBinarySensorEntityDescription(
        key="left_rear_door_open",
        attr_key="left_rear_door_open",
        name="Left rear door",
        device_class=BinarySensorDeviceClass.DOOR,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    AudiBinarySensorEntityDescription(
        key="right_rear_door_open",
        attr_key="right_rear_door_open",
        name="Right rear door",
        device_class=BinarySensorDeviceClass.DOOR,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    AudiBinarySensorEntityDescription(
        key="left_front_window_open",
        attr_key="left_front_window_open",
        name="Left front window",
        device_class=BinarySensorDeviceClass.WINDOW,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    AudiBinarySensorEntityDescription(
        key="right_front_window_open",
        attr_key="right_front_window_open",
        name="Right front window",
        device_class=BinarySensorDeviceClass.WINDOW,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    AudiBinarySensorEntityDescription(
        key="left_rear_window_open",
        attr_key="left_rear_window_open",
        name="Left rear window",
        device_class=BinarySensorDeviceClass.WINDOW,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    AudiBinarySensorEntityDescription(
        key="right_rear_window_open",
        attr_key="right_rear_window_open",
        name="Right rear window",
        device_class=BinarySensorDeviceClass.WINDOW,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    AudiBinarySensorEntityDescription(
        key="braking_status",
        attr_key="braking_status",
        name="Braking status",
        device_class=BinarySensorDeviceClass.SAFETY,
        icon="mdi:car-brake-abs",
    ),
    AudiBinarySensorEntityDescription(
        key="oil_level_binary",
        attr_key="oil_level_binary",
        name="Oil Level Binary",
        icon="mdi:oil",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    AudiBinarySensorEntityDescription(
        key="is_moving",
        attr_key="is_moving",
        name="Is moving",
        icon="mdi:motion-outline",
        device_class=BinarySensorDeviceClass.MOVING,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    AudiBinarySensorEntityDescription(
        key="warning_lights_active",
        attr_key="warning_lights_active",
        name="Warning lights",
        icon="mdi:car-wrench",
        device_class=BinarySensorDeviceClass.PROBLEM,
        extra_attrs_fn=_warning_light_attrs,
    ),
    AudiBinarySensorEntityDescription(
        key="low_12v_battery",
        attr_key="low_12v_battery",
        name="12 V battery low",
        icon="mdi:car-battery",
        device_class=BinarySensorDeviceClass.BATTERY,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    AudiBinarySensorEntityDescription(
        key="vehicle_online",
        attr_key="vehicle_online",
        name="Vehicle online",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    AudiBinarySensorEntityDescription(
        key="remote_access_limited",
        attr_key="remote_access_limited",
        name="Remote access limited",
        icon="mdi:remote-off",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        extra_attrs_fn=_remote_access_attrs,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    runtime_data: AudiRuntimeData = config_entry.runtime_data
    entities: list[BinarySensorEntity] = [
        AudiBinarySensor(runtime_data.coordinator, description, vehicle)
        for config_vehicle in runtime_data.account.config_vehicles
        for description in BINARY_SENSOR_DESCRIPTIONS
        if should_create_entity(
            hass,
            "binary_sensor",
            description.key,
            vehicle := config_vehicle.vehicle,
            description.attr_key,
        )
    ]
    entities.extend(
        AudiCloudConnectionSensor(runtime_data.coordinator, config_vehicle.vehicle)
        for config_vehicle in runtime_data.account.config_vehicles
    )
    async_add_entities(entities)


class AudiCloudConnectionSensor(AudiEntity, BinarySensorEntity):
    """Whether Home Assistant is still getting this car's data from Audi.

    Every other entity goes unavailable or, worse, keeps its last value when
    the polling breaks, and neither can be told from a parked car at a glance.
    This one stays available and says so, with when it last worked and what
    went wrong since, so an automation can raise the alarm.
    """

    _attr_translation_key = "cloud_connection"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        coordinator: AudiDataUpdateCoordinator,
        vehicle: Any,
    ) -> None:
        super().__init__(coordinator, vehicle)
        self._attr_unique_id = entity_unique_id(
            vehicle, "binary_sensor", "cloud_connection"
        )

    @property
    def available(self) -> bool:
        return True

    @property
    def is_on(self) -> bool:
        return bool(
            self.coordinator.last_update_success
            and getattr(self._vehicle, "failed_polls", 0) == 0
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        last = getattr(self._vehicle, "last_successful_poll", None)
        return {
            "last_success": last.isoformat() if last is not None else None,
            "failed_polls": getattr(self._vehicle, "failed_polls", 0),
            "last_error": getattr(self._vehicle, "last_poll_error", None),
        }


class AudiBinarySensor(AudiEntity, BinarySensorEntity):
    """Representation of an Audi binary sensor."""

    entity_description: AudiBinarySensorEntityDescription

    def __init__(
        self,
        coordinator: AudiDataUpdateCoordinator,
        description: AudiBinarySensorEntityDescription,
        vehicle: Any,
    ) -> None:
        super().__init__(coordinator, vehicle)
        self.entity_description = description
        self._attr_translation_key = description.key
        self._attr_unique_id = entity_unique_id(
            vehicle, "binary_sensor", description.key
        )

    @property
    def is_on(self) -> bool | None:
        val = getattr(self._vehicle, self.entity_description.attr_key, None)
        if isinstance(val, (bool, list)):
            return bool(val)
        elif isinstance(val, str):
            return val != "Normal"
        return val

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.extra_attrs_fn is not None:
            return self.entity_description.extra_attrs_fn(self._vehicle)
        return None


__all__ = ["AudiBinarySensor", "AudiCloudConnectionSensor", "async_setup_entry"]
