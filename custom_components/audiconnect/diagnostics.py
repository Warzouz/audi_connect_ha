"""Diagnostics download for a config entry.

What it is for: when a value looks wrong or an entity is missing, the answer is
almost always in what the car actually reported, and nobody should have to
turn on debug logging and wait for the next poll to see it.

What it must not contain: anything that identifies the car, its owner or where
it is. The VIN, the account, the tokens, the S-PIN, coordinates and addresses
are removed, because this file is made to be attached to an issue.
"""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

REDACTED = "**REDACTED**"

# Keys whose value is removed whatever it is, compared in lower case.
_SECRET_KEYS = frozenset(
    {
        "password",
        "username",
        "spin",
        "refresh_token",
        "access_token",
        "id_token",
        "token",
        "filter_vins",
        "vin",
        "csid",
        "email",
        "userid",
        "user_id",
        "nickname",
        "licenseplate",
        "lat",
        "lon",
        "lng",
        "position",
        "positions",
        "location",
        "name",
        "title",
    }
)
# Keys removed when they merely contain one of these.
_SECRET_FRAGMENTS = (
    "latitude",
    "longitude",
    "coordinate",
    "address",
    "geo",
    "token",
    "password",
)

# What is read from each vehicle, by property name. Anything missing or
# failing is left out rather than breaking the download.
_VEHICLE_PROPERTIES = (
    "model",
    "model_year",
    "model_family",
    "last_update_time",
    "mileage",
    "climatisation_state",
    "window_heating_state",
    "window_heating_by_location",
    "warning_lights",
    "vehicle_online",
    "battery_power_level",
    "daily_power_budget_available",
    "daily_power_budget_warning",
    "lv_battery_support",
    "low_12v_battery",
    "remote_access_limited",
    "hv_battery_temperature",
    "charging_state",
    "is_moving",
    "last_command_details",
    "failed_polls",
    "last_poll_error",
    "support_trip_data",
    "session_rejected",
)


def _is_secret_key(key: Any) -> bool:
    if not isinstance(key, str):
        return False
    lowered = key.lower()
    return lowered in _SECRET_KEYS or any(f in lowered for f in _SECRET_FRAGMENTS)


def redact(value: Any, vins: tuple[str, ...] = ()) -> Any:
    """A copy of ``value`` without identifying data.

    Keys are matched by name, and every string is also searched for the VINs,
    because a VIN turns up inside URLs and error messages as well as under a
    key that says so.
    """
    if isinstance(value, dict):
        return {
            str(key): REDACTED if _is_secret_key(key) else redact(item, vins)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple, set, frozenset)):
        items = [redact(item, vins) for item in value]
        return sorted(items, key=str) if isinstance(value, (set, frozenset)) else items
    if isinstance(value, str):
        text = value
        for vin in vins:
            if not vin:
                continue
            for form in (vin, vin.upper(), vin.lower()):
                text = text.replace(form, REDACTED)
        return text
    if value is None or isinstance(value, (bool, int, float)):
        return value
    # Datetimes, enums and anything else: their text is enough here.
    return redact(str(value), vins)


def _vehicle_diagnostics(vehicle: Any, index: int) -> dict[str, Any]:
    data: dict[str, Any] = {"vehicle": index}
    for name in _VEHICLE_PROPERTIES:
        try:
            data[name] = getattr(vehicle, name)
        except Exception as err:  # noqa: BLE001
            data[name] = f"<{type(err).__name__}>"
    try:
        data["capabilities"] = sorted(vehicle.capabilities)
    except Exception:  # noqa: BLE001
        data["capabilities"] = None
    last_poll = getattr(vehicle, "last_successful_poll", None)
    data["last_successful_poll"] = last_poll.isoformat() if last_poll else None
    data["parsed_state_keys"] = sorted(
        str(k) for k in getattr(getattr(vehicle, "_vehicle", None), "state", {}) or {}
    )
    data["raw_status"] = getattr(vehicle, "raw_status", None)
    return data


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, config_entry: ConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    runtime_data = getattr(config_entry, "runtime_data", None)
    result: dict[str, Any] = {
        "entry": {
            "version": config_entry.version,
            "data": dict(config_entry.data),
            "options": dict(config_entry.options),
        }
    }
    if runtime_data is None:
        return redact(result)

    coordinator = runtime_data.coordinator
    vehicles = [
        cv.vehicle
        for cv in runtime_data.account.config_vehicles
        if getattr(cv, "vehicle", None) is not None
    ]
    vins = tuple(str(v.vin) for v in vehicles)

    interval = coordinator.update_interval
    result["polling"] = {
        "configured_minutes": coordinator.base_interval,
        "current_minutes": interval.total_seconds() / 60 if interval else None,
        "adaptive": coordinator.adaptive,
        "last_update_success": coordinator.last_update_success,
        "failed_updates": coordinator.failed_updates,
        "remaining_calls": coordinator._remaining_calls(),
    }
    result["vehicles"] = [
        _vehicle_diagnostics(vehicle, index) for index, vehicle in enumerate(vehicles)
    ]
    preheat = getattr(runtime_data, "preheat", None)
    if preheat is not None:
        schedules = []
        for vehicle in vehicles:
            next_start = preheat.next_start(vehicle.vin)
            schedules.append(
                {
                    **preheat.schedule(vehicle.vin).as_dict(),
                    "next_start": next_start.isoformat() if next_start else None,
                }
            )
        result["scheduled_preheat"] = schedules
    return redact(result, vins)


__all__ = ["async_get_config_entry_diagnostics", "redact"]
