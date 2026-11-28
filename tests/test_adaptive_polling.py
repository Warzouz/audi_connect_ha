"""How often to ask Audi, given what the car is doing.

A fixed interval is wrong twice a day: too slow while the car charges or warms
up, when the numbers move by the minute, and wasted overnight, when nothing
moves at all.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from custom_components.audiconnect.coordinator import (
    ACTIVE_POLL_MINUTES,
    LOW_CALL_ALLOWANCE,
    QUIET_POLL_MINUTES,
    poll_interval_minutes,
    vehicle_is_active,
)

BASE = 15


def _car(**kwargs):
    defaults = {
        "charging_state": "notReadyForCharging",
        "climatisation_state": "off",
        "window_heating_active": False,
        "is_moving": False,
    }
    return SimpleNamespace(**{**defaults, **kwargs})


@pytest.mark.parametrize(
    "car",
    [
        _car(charging_state="charging"),
        _car(charging_state="Charging"),
        _car(climatisation_state="heating"),
        _car(climatisation_state="ventilation"),
        _car(window_heating_active=True),
        _car(is_moving=True),
    ],
)
def test_a_car_doing_something_is_active(car):
    assert vehicle_is_active(car) is True


@pytest.mark.parametrize(
    "car",
    [
        _car(),
        _car(climatisation_state="invalid"),
        _car(climatisation_state=None, charging_state=None, is_moving=None),
        _car(window_heating_active=None),
    ],
)
def test_a_parked_car_is_not(car):
    assert vehicle_is_active(car) is False


def test_polling_speeds_up_while_a_car_is_active():
    assert poll_interval_minutes(BASE, [_car(is_moving=True)], 14, 40) == (
        ACTIVE_POLL_MINUTES
    )


def test_one_active_car_is_enough():
    cars = [_car(), _car(charging_state="charging")]
    assert poll_interval_minutes(BASE, cars, 2, None) == ACTIVE_POLL_MINUTES


def test_a_shorter_configured_interval_is_never_lengthened_by_activity():
    assert poll_interval_minutes(3, [_car(is_moving=True)], 14, 40) == 3


def test_it_does_not_speed_up_when_few_calls_remain():
    """Commands draw on the same allowance. They matter more than a fresher
    number."""
    cars = [_car(charging_state="charging")]
    assert poll_interval_minutes(BASE, cars, 14, LOW_CALL_ALLOWANCE - 1) == BASE
    assert poll_interval_minutes(BASE, cars, 14, LOW_CALL_ALLOWANCE) == (
        ACTIVE_POLL_MINUTES
    )


@pytest.mark.parametrize("hour", [23, 0, 3, 5])
def test_a_parked_car_is_left_alone_overnight(hour):
    assert poll_interval_minutes(BASE, [_car()], hour, 40) == QUIET_POLL_MINUTES


@pytest.mark.parametrize("hour", [6, 12, 22])
def test_by_day_the_configured_interval_applies(hour):
    assert poll_interval_minutes(BASE, [_car()], hour, 40) == BASE


def test_a_car_charging_overnight_is_still_followed():
    cars = [_car(charging_state="charging")]
    assert poll_interval_minutes(BASE, cars, 2, 40) == ACTIVE_POLL_MINUTES


def test_a_longer_configured_interval_is_kept_overnight():
    assert poll_interval_minutes(120, [_car()], 2, 40) == 120


def test_with_no_car_known_yet_nothing_is_changed():
    assert poll_interval_minutes(BASE, [], 2, None) == BASE
