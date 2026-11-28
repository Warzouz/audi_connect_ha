"""Scheduled preheating: the car warm at a set time.

The car has departure timers of its own and reports them, but no route to
write them is known: neither of the open clients of this API has one, and
guessing at a write against a real vehicle is not how to find out. So the
schedule is kept here and the integration sends the ordinary climatisation
start a little before the departure time. The start uses the settings stored in
the car (temperature, window heating), like the myAudi app's own button.

What that costs compared with a timer in the car: Home Assistant has to be
running at the time, and the car has to be reachable. What it buys: it works on
every car that can be climatised remotely at all.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_track_point_in_time
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1

# Climatisation is started this long before the departure time. Long enough to
# warm the cabin and clear the glass, short enough not to run out before the
# driver arrives.
PREHEAT_LEAD = timedelta(minutes=15)

MODE_ONCE = "once"
MODE_WEEKDAYS = "weekdays"
MODE_DAILY = "daily"
MODES = (MODE_ONCE, MODE_WEEKDAYS, MODE_DAILY)

DEFAULT_TIME = time(7, 30)

EVENT_PREHEAT = f"{DOMAIN}_scheduled_preheat"

# The schedule is offered on the cars the climate entity is offered on.
PREHEAT_BACKING_ATTR = "climatisation_state"


def _day_allowed(day: datetime, mode: str) -> bool:
    return mode != MODE_WEEKDAYS or day.weekday() < 5


def next_start(now: datetime, departure: time, mode: str) -> datetime:
    """When climatisation next has to start for a departure at ``departure``.

    ``now`` is a local, aware time. The answer is strictly in the future, so a
    schedule armed at 07:20 for 07:30 waits for tomorrow rather than firing a
    start that would be five minutes late for today. The weekday rule applies
    to the day of the departure.
    """
    for offset in range(8):
        day = now + timedelta(days=offset)
        leaving = day.replace(
            hour=departure.hour,
            minute=departure.minute,
            second=0,
            microsecond=0,
        )
        start = leaving - PREHEAT_LEAD
        if start > now and _day_allowed(leaving, mode):
            return start
    # Unreachable: one of eight consecutive days is always allowed.
    raise RuntimeError("no start time found")


@dataclass
class PreheatSchedule:
    """One vehicle's schedule."""

    departure: time = DEFAULT_TIME
    mode: str = MODE_ONCE
    armed: bool = False
    last_run: str | None = None
    last_result: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "departure": self.departure.strftime("%H:%M"),
            "mode": self.mode,
            "armed": self.armed,
            "last_run": self.last_run,
            "last_result": self.last_result,
        }

    @classmethod
    def from_dict(cls, data: Any) -> PreheatSchedule:
        schedule = cls()
        if not isinstance(data, dict):
            return schedule
        try:
            hour, minute = str(data.get("departure", "")).split(":")[:2]
            schedule.departure = time(int(hour), int(minute))
        except (ValueError, TypeError):
            pass
        if data.get("mode") in MODES:
            schedule.mode = data["mode"]
        schedule.armed = bool(data.get("armed", False))
        schedule.last_run = data.get("last_run")
        schedule.last_result = data.get("last_result")
        return schedule


class PreheatManager:
    """Keeps the schedules of one account and starts climatisation on time."""

    def __init__(self, hass: HomeAssistant, entry_id: str, account: Any) -> None:
        self.hass = hass
        self._account = account
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.preheat.{entry_id}"
        )
        self._schedules: dict[str, PreheatSchedule] = {}
        self._timers: dict[str, CALLBACK_TYPE] = {}
        self._next: dict[str, datetime] = {}
        self._listeners: dict[str, list[Callable[[], None]]] = {}

    async def async_load(self) -> None:
        stored = await self._store.async_load() or {}
        for vin, data in stored.items():
            self._schedules[vin] = PreheatSchedule.from_dict(data)
        for vin in self._schedules:
            self._reschedule(vin)

    @callback
    def async_stop(self) -> None:
        for cancel in self._timers.values():
            cancel()
        self._timers.clear()
        self._next.clear()

    def schedule(self, vin: str) -> PreheatSchedule:
        return self._schedules.setdefault(vin.lower(), PreheatSchedule())

    def next_start(self, vin: str) -> datetime | None:
        return self._next.get(vin.lower())

    @callback
    def async_add_listener(self, vin: str, update: Callable[[], None]) -> CALLBACK_TYPE:
        """Be told when this vehicle's schedule changes. The three entities
        that show one schedule have to move together."""
        listeners = self._listeners.setdefault(vin.lower(), [])
        listeners.append(update)

        @callback
        def remove() -> None:
            if update in listeners:
                listeners.remove(update)

        return remove

    @callback
    def async_update(self, vin: str, **changes: Any) -> None:
        """Change a schedule, save it and re-plan the next start."""
        schedule = self.schedule(vin)
        for key, value in changes.items():
            setattr(schedule, key, value)
        self._changed(vin)

    @callback
    def _changed(self, vin: str) -> None:
        vin = vin.lower()
        self._reschedule(vin)
        self._store.async_delay_save(self._data_to_save, 1)
        for update in list(self._listeners.get(vin, [])):
            update()

    def _data_to_save(self) -> dict[str, Any]:
        return {vin: schedule.as_dict() for vin, schedule in self._schedules.items()}

    @callback
    def _reschedule(self, vin: str) -> None:
        vin = vin.lower()
        if cancel := self._timers.pop(vin, None):
            cancel()
        self._next.pop(vin, None)
        schedule = self.schedule(vin)
        if not schedule.armed:
            return
        start = next_start(dt_util.now(), schedule.departure, schedule.mode)
        self._next[vin] = start

        async def _fire(_now: datetime) -> None:
            await self._async_run(vin)

        self._timers[vin] = async_track_point_in_time(self.hass, _fire, start)

    async def _async_run(self, vin: str) -> None:
        """Start climatisation for a scheduled departure."""
        schedule = self.schedule(vin)
        self._timers.pop(vin, None)
        self._next.pop(vin, None)
        if not schedule.armed:
            return

        connection = self._account.connection
        vehicle = next(
            (v for v in connection.vehicles if v.vin.lower() == vin),
            None,
        )
        if vehicle is not None and getattr(vehicle, "is_moving", None) is True:
            # Someone left early. Climatising a car being driven does nothing
            # useful and would only show up as a refused command.
            result = "skipped_moving"
        else:
            try:
                succeeded = await connection.set_vehicle_climatisation(vin, True)
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Scheduled preheating failed: %s", type(err).__name__)
                succeeded = False
            if succeeded:
                result = "started"
            else:
                last = connection.last_command(vin) or {}
                result = last.get("status") or "error"

        schedule.last_run = dt_util.now().isoformat(timespec="seconds")
        schedule.last_result = result
        if schedule.mode == MODE_ONCE:
            schedule.armed = False
        self.hass.bus.async_fire(
            EVENT_PREHEAT,
            {"vin": "*" * max(len(vin) - 4, 0) + vin[-4:].upper(), "result": result},
        )
        self._changed(vin)


__all__ = [
    "DEFAULT_TIME",
    "EVENT_PREHEAT",
    "MODES",
    "MODE_DAILY",
    "MODE_ONCE",
    "MODE_WEEKDAYS",
    "PREHEAT_BACKING_ATTR",
    "PREHEAT_LEAD",
    "PreheatManager",
    "PreheatSchedule",
    "next_start",
]
