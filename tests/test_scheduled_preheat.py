"""Scheduled preheating: the car warm at a set time.

The schedule lives in Home Assistant and sends the ordinary climatisation
start, because no route to write the car's own departure timers is known.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, time, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from custom_components.audiconnect import preheat
from custom_components.audiconnect.preheat import (
    EVENT_PREHEAT,
    MODE_DAILY,
    MODE_ONCE,
    MODE_WEEKDAYS,
    PREHEAT_LEAD,
    PreheatManager,
    PreheatSchedule,
    next_start,
)

PARIS = ZoneInfo("Europe/Paris")
VIN = "wauzzz00000000001"


def _at(day: int, hour: int, minute: int = 0) -> datetime:
    # November 2026: the 28th is a Saturday, the 30th a Monday.
    return datetime(2026, 11, day, hour, minute, tzinfo=PARIS)


# --- when ---------------------------------------------------------------------


def test_it_starts_a_quarter_of_an_hour_before_departure():
    start = next_start(_at(27, 22), time(7, 30), MODE_ONCE)
    assert start == _at(28, 7, 30) - PREHEAT_LEAD
    assert start == _at(28, 7, 15)


def test_armed_too_late_for_today_it_waits_for_tomorrow():
    """07:20 for a 07:30 departure: a start now would be five minutes late."""
    assert next_start(_at(27, 7, 20), time(7, 30), MODE_DAILY) == _at(28, 7, 15)


def test_armed_in_time_it_runs_today():
    assert next_start(_at(27, 7, 10), time(7, 30), MODE_DAILY) == _at(27, 7, 15)


def test_weekdays_skip_the_weekend():
    # Friday evening: Saturday and Sunday are skipped.
    assert next_start(_at(27, 20), time(7, 30), MODE_WEEKDAYS) == _at(30, 7, 15)


def test_the_weekday_is_the_day_of_the_departure_not_of_the_start():
    """A 00:05 departure on Monday starts on Sunday at 23:50."""
    start = next_start(_at(28, 12), time(0, 5), MODE_WEEKDAYS)
    assert start == _at(29, 23, 50)
    assert (start + PREHEAT_LEAD).weekday() == 0


def test_the_answer_is_always_in_the_future():
    now = _at(28, 7, 15)
    assert next_start(now, time(7, 30), MODE_DAILY) > now


# --- what is kept -------------------------------------------------------------


def test_a_schedule_survives_storage():
    schedule = PreheatSchedule(
        departure=time(6, 45), mode=MODE_WEEKDAYS, armed=True, last_result="started"
    )
    assert PreheatSchedule.from_dict(schedule.as_dict()) == schedule


@pytest.mark.parametrize(
    "stored",
    [None, "nonsense", {}, {"departure": "25:99"}, {"mode": "sometimes"}],
)
def test_damaged_storage_gives_a_disarmed_default(stored):
    schedule = PreheatSchedule.from_dict(stored)
    assert schedule.armed is False
    assert schedule.departure == time(7, 30)
    assert schedule.mode == MODE_ONCE


# --- the run ------------------------------------------------------------------


class _Connection:
    def __init__(self, succeeded=True, moving=False, raises=None) -> None:
        self.succeeded = succeeded
        self.raises = raises
        self.sent: list[tuple[str, bool]] = []
        self.vehicles = [SimpleNamespace(vin=VIN.upper(), is_moving=moving)]

    async def set_vehicle_climatisation(self, vin, start):
        self.sent.append((vin, start))
        if self.raises:
            raise self.raises
        return self.succeeded

    def last_command(self, vin):
        return {"status": "no_response"}


class _Store:
    def __init__(self) -> None:
        self.saved = None

    def async_delay_save(self, data_func, delay):
        self.saved = data_func()


def _manager(monkeypatch, connection, now=None):
    now = now or _at(27, 22)
    monkeypatch.setattr(preheat.dt_util, "now", lambda: now)
    tracked: list[datetime] = []

    def _track(hass, action, point_in_time):
        tracked.append(point_in_time)
        return lambda: tracked.remove(point_in_time)

    monkeypatch.setattr(preheat, "async_track_point_in_time", _track)
    events: list[tuple[str, dict]] = []
    hass = SimpleNamespace(
        bus=SimpleNamespace(async_fire=lambda name, data: events.append((name, data)))
    )
    manager = PreheatManager.__new__(PreheatManager)
    manager.hass = hass
    manager._account = SimpleNamespace(connection=connection)
    manager._store = _Store()
    manager._schedules = {}
    manager._timers = {}
    manager._next = {}
    manager._listeners = {}
    return manager, tracked, events


def test_arming_plans_the_start_and_saves(monkeypatch):
    manager, tracked, _events = _manager(monkeypatch, _Connection())
    manager.async_update(VIN, departure=time(7, 30), armed=True)
    assert tracked == [_at(28, 7, 15)]
    assert manager.next_start(VIN) == _at(28, 7, 15)
    assert manager._store.saved[VIN]["armed"] is True
    assert manager._store.saved[VIN]["departure"] == "07:30"


def test_disarming_cancels_the_planned_start(monkeypatch):
    manager, tracked, _events = _manager(monkeypatch, _Connection())
    manager.async_update(VIN, armed=True)
    manager.async_update(VIN, armed=False)
    assert tracked == []
    assert manager.next_start(VIN) is None


def test_changing_the_time_replaces_the_planned_start(monkeypatch):
    manager, tracked, _events = _manager(monkeypatch, _Connection())
    manager.async_update(VIN, armed=True)
    manager.async_update(VIN, departure=time(6, 0))
    assert tracked == [_at(28, 5, 45)]


def test_the_entities_are_told(monkeypatch):
    manager, _tracked, _events = _manager(monkeypatch, _Connection())
    calls: list[int] = []
    remove = manager.async_add_listener(VIN.upper(), lambda: calls.append(1))
    manager.async_update(VIN, armed=True)
    assert calls == [1]
    remove()
    manager.async_update(VIN, armed=False)
    assert calls == [1]


def test_a_run_starts_climatisation_and_a_single_run_disarms(monkeypatch):
    connection = _Connection()
    manager, _tracked, events = _manager(monkeypatch, connection)
    manager.async_update(VIN, armed=True, mode=MODE_ONCE)
    asyncio.run(manager._async_run(VIN))
    assert connection.sent == [(VIN, True)]
    schedule = manager.schedule(VIN)
    assert schedule.last_result == "started"
    assert schedule.armed is False
    assert manager.next_start(VIN) is None
    name, data = events[-1]
    assert name == EVENT_PREHEAT
    assert data["result"] == "started"


def test_the_event_does_not_carry_the_vin(monkeypatch):
    manager, _tracked, events = _manager(monkeypatch, _Connection())
    manager.async_update(VIN, armed=True)
    asyncio.run(manager._async_run(VIN))
    assert events[-1][1]["vin"] == "*" * 13 + "0001"


def test_a_repeating_schedule_plans_the_next_day(monkeypatch):
    manager, _tracked, _events = _manager(monkeypatch, _Connection())
    manager.async_update(VIN, armed=True, mode=MODE_DAILY)
    asyncio.run(manager._async_run(VIN))
    assert manager.schedule(VIN).armed is True
    assert manager.next_start(VIN) == _at(28, 7, 15)


def test_a_car_being_driven_is_not_climatised(monkeypatch):
    """Someone left early."""
    connection = _Connection(moving=True)
    manager, _tracked, _events = _manager(monkeypatch, connection)
    manager.async_update(VIN, armed=True, mode=MODE_DAILY)
    asyncio.run(manager._async_run(VIN))
    assert connection.sent == []
    assert manager.schedule(VIN).last_result == "skipped_moving"


def test_a_failed_start_is_recorded_with_its_reason(monkeypatch):
    connection = _Connection(succeeded=False)
    manager, _tracked, _events = _manager(monkeypatch, connection)
    manager.async_update(VIN, armed=True, mode=MODE_DAILY)
    asyncio.run(manager._async_run(VIN))
    assert manager.schedule(VIN).last_result == "no_response"
    # Still armed: tomorrow is another day.
    assert manager.schedule(VIN).armed is True


def test_an_exception_does_not_break_the_schedule(monkeypatch):
    connection = _Connection(raises=RuntimeError("boom"))
    manager, _tracked, _events = _manager(monkeypatch, connection)
    manager.async_update(VIN, armed=True, mode=MODE_DAILY)
    asyncio.run(manager._async_run(VIN))
    assert manager.schedule(VIN).last_result == "no_response"
    assert manager.next_start(VIN) is not None


def test_a_run_after_disarming_does_nothing(monkeypatch):
    connection = _Connection()
    manager, _tracked, _events = _manager(monkeypatch, connection)
    manager.async_update(VIN, armed=False)
    asyncio.run(manager._async_run(VIN))
    assert connection.sent == []


def test_stopping_cancels_every_timer(monkeypatch):
    manager, tracked, _events = _manager(monkeypatch, _Connection())
    manager.async_update(VIN, armed=True)
    manager.async_stop()
    assert tracked == []
    assert manager.next_start(VIN) is None


def test_lead_time_is_a_quarter_of_an_hour():
    assert timedelta(minutes=15) == PREHEAT_LEAD
