"""What the car says about itself and was never read: window heating actually
running, warning lights, whether it can be reached at all.

All of it arrives in the status report the integration already fetches on every
poll. None of it costs a request.
"""

from __future__ import annotations

import asyncio
import copy
from types import SimpleNamespace

import pytest

from custom_components.audiconnect.audi_connect_account import AudiConnectVehicle
from custom_components.audiconnect.audi_models import VehicleDataResponse
from custom_components.audiconnect.binary_sensor import AudiCloudConnectionSensor
from custom_components.audiconnect.switch import AudiWindowHeatingSwitch

from tests.fixture_q8_etron import PAYLOAD

VIN = "WAUZZZ00000000001"
TS = "2026-11-28T15:00:00Z"


def states_of(payload):
    return {s["name"]: s["value"] for s in VehicleDataResponse(payload).states}


def _payload(**jobs):
    payload = copy.deepcopy(PAYLOAD)
    for name, value in jobs.items():
        payload[name] = value
    return payload


def _window_heating(front: str, rear: str) -> dict:
    return {
        "windowHeatingStatus": {
            "value": {
                "carCapturedTimestamp": TS,
                "windowHeatingStatus": [
                    {"windowLocation": "front", "windowHeatingState": front},
                    {"windowLocation": "rear", "windowHeatingState": rear},
                ],
            }
        }
    }


def _with_window_heating(front: str, rear: str) -> dict:
    payload = copy.deepcopy(PAYLOAD)
    payload["climatisation"].update(_window_heating(front, rear))
    return payload


def _vehicle(**state) -> AudiConnectVehicle:
    service = SimpleNamespace(uses_auth0=True)
    vehicle = AudiConnectVehicle(service, SimpleNamespace(vin=VIN))
    vehicle._vehicle.state.update(state)
    return vehicle


# --- window heating ---------------------------------------------------------


def test_one_heated_window_is_window_heating_on():
    states = states_of(_with_window_heating("off", "on"))
    assert states["windowHeatingState"] == "on"
    assert states["windowHeatingByLocation"] == {"front": "off", "rear": "on"}


def test_both_off_is_off():
    assert states_of(_with_window_heating("off", "off"))["windowHeatingState"] == "off"


def test_a_car_with_nothing_to_say_is_not_reported_as_off():
    """A Q8 e-tron at rest answers "invalid" for both windows."""
    assert (
        states_of(_with_window_heating("invalid", "invalid"))["windowHeatingState"]
        == "invalid"
    )
    assert _vehicle(windowHeatingState="invalid").window_heating_active is None
    assert _vehicle(windowHeatingState="off").window_heating_active is False
    assert _vehicle(windowHeatingState="on").window_heating_active is True


class _Conn:
    def __init__(self, result: bool = True) -> None:
        self.result = result
        self.sent: list[tuple[str, bool]] = []

    async def set_vehicle_window_heating(self, vin, activate):
        self.sent.append((vin, activate))
        return self.result

    def last_command_failure(self, vin):
        return "the vehicle did not answer after 2 attempts"


class _Coord:
    last_update_success = True

    def __init__(self, result: bool = True) -> None:
        self.account = SimpleNamespace(connection=_Conn(result))
        self.refreshed = 0

    async def async_request_refresh(self) -> None:
        self.refreshed += 1


def _switch(vehicle, result: bool = True):
    coord = _Coord(result)
    switch = AudiWindowHeatingSwitch(coord, vehicle)
    switch.async_write_ha_state = lambda: None
    return coord, switch


def test_the_switch_reads_the_car_not_the_setting():
    """The setting was on for hours on a parked car. The glass was not heated."""
    vehicle = _vehicle(windowHeatingState="off", climatisationWindowHeatingEnabled=True)
    _coord, switch = _switch(vehicle)
    assert switch.is_on is False
    assert switch.assumed_state is False


def test_the_switch_sends_the_window_heating_command():
    vehicle = _vehicle(windowHeatingState="off")
    coord, switch = _switch(vehicle)
    asyncio.run(switch.async_turn_on())
    assert coord.account.connection.sent == [(VIN.lower(), True)]
    # Shown on at once: the car reports the change a poll or two later.
    assert switch.is_on is True
    assert coord.refreshed == 1


def test_the_switch_believes_the_car_once_it_reports_the_change():
    vehicle = _vehicle(windowHeatingState="off")
    _coord, switch = _switch(vehicle)
    switch.hass = None
    asyncio.run(switch.async_turn_on())
    vehicle._vehicle.state["windowHeatingState"] = "on"
    switch._handle_coordinator_update()
    assert switch._assumed is None
    assert switch.is_on is True


def test_without_a_reading_the_switch_says_it_is_assuming():
    vehicle = _vehicle(windowHeatingState="invalid")
    _coord, switch = _switch(vehicle)
    assert switch.is_on is None
    assert switch.assumed_state is True
    asyncio.run(switch.async_turn_on())
    assert switch.is_on is True
    assert switch.assumed_state is True


def test_a_failed_command_leaves_the_switch_alone_and_says_why():
    from homeassistant.exceptions import HomeAssistantError

    vehicle = _vehicle(windowHeatingState="off")
    _coord, switch = _switch(vehicle, result=False)
    with pytest.raises(HomeAssistantError, match="did not answer after 2 attempts"):
        asyncio.run(switch.async_turn_on())
    assert switch.is_on is False


# --- warning lights ---------------------------------------------------------


def test_no_warning_light_is_an_answer():
    """The empty value has to replace a list from an earlier poll."""
    payload = _payload(vehicleHealthWarnings={"warningLights": {"value": {}}})
    assert states_of(payload)["warningLights"] == []
    vehicle = _vehicle(warningLights=[])
    assert vehicle.warning_lights_active is False
    assert vehicle.warning_lights_active_supported is True


def test_a_lit_warning_is_kept_with_its_text():
    payload = _payload(
        vehicleHealthWarnings={
            "warningLights": {
                "value": {
                    "carCapturedTimestamp": TS,
                    "mileage_km": 15974,
                    "warningLights": [
                        {
                            "text": "Tyre pressure: check",
                            "category": "TIRE",
                            "priority": "2",
                            "iconName": "tyre",
                            "iconColor": "yellow",
                            "messageId": "0x12",
                        }
                    ],
                }
            }
        }
    )
    lights = states_of(payload)["warningLights"]
    assert lights == [
        {
            "text": "Tyre pressure: check",
            "category": "TIRE",
            "priority": "2",
            "icon": "tyre",
            "color": "yellow",
            "id": "0x12",
        }
    ]
    assert _vehicle(warningLights=lights).warning_lights_active is True


def test_a_car_that_does_not_report_warnings_gets_no_sensor():
    vehicle = _vehicle()
    assert vehicle.warning_lights_active is None
    assert vehicle.warning_lights_active_supported is False


# --- can the car be reached -------------------------------------------------


def test_readiness_is_parsed():
    payload = _payload(
        readiness={
            "readinessStatus": {
                "value": {
                    "connectionState": {
                        "isOnline": True,
                        "isActive": False,
                        "batteryPowerLevel": "comfort",
                        "dailyPowerBudgetAvailable": True,
                    },
                    "connectionWarning": {
                        "insufficientBatteryLevelWarning": False,
                        "dailyPowerBudgetWarning": False,
                    },
                }
            }
        }
    )
    states = states_of(payload)
    assert states["connectionOnline"] is True
    assert states["connectionActive"] is False
    assert states["batteryPowerLevel"] == "comfort"
    assert states["dailyPowerBudgetAvailable"] is True
    # False is an answer and has to survive the parse.
    assert states["insufficientBatteryLevelWarning"] is False
    assert states["dailyPowerBudgetWarning"] is False


@pytest.mark.parametrize(
    ("state", "limited"),
    [
        ({"connectionOnline": True, "dailyPowerBudgetAvailable": True}, False),
        ({"connectionOnline": False, "dailyPowerBudgetAvailable": True}, True),
        ({"connectionOnline": True, "dailyPowerBudgetAvailable": False}, True),
        ({"connectionOnline": True, "insufficientBatteryLevelWarning": True}, True),
        ({}, None),
    ],
)
def test_remote_access_is_limited_when_the_car_says_so(state, limited):
    assert _vehicle(**state).remote_access_limited is limited


def test_battery_temperature_is_converted_from_kelvin():
    payload = copy.deepcopy(PAYLOAD)
    payload["measurements"]["temperatureBatteryStatus"] = {
        "value": {
            "carCapturedTimestamp": TS,
            "temperatureHvBatteryMin_K": 288.15,
            "temperatureHvBatteryMax_K": 290.65,
        }
    }
    states = states_of(payload)
    assert states["hvBatteryTemperatureMin"] == 15.0
    assert states["hvBatteryTemperatureMax"] == 17.5


# --- is Home Assistant still getting data -----------------------------------


def test_the_connection_sensor_stays_available_and_says_what_failed():
    vehicle = _vehicle()
    coord = _Coord()
    sensor = AudiCloudConnectionSensor(coord, vehicle)
    vehicle._poll_finished(True)
    assert sensor.available is True
    assert sensor.is_on is True

    vehicle._poll_finished(False, "status report: TimeoutError")
    vehicle._poll_finished(False, "status report: TimeoutError")
    assert sensor.available is True
    assert sensor.is_on is False
    attrs = sensor.extra_state_attributes
    assert attrs["failed_polls"] == 2
    assert attrs["last_error"] == "status report: TimeoutError"
    assert attrs["last_success"] is not None

    vehicle._poll_finished(True)
    assert sensor.is_on is True
    assert sensor.extra_state_attributes["last_error"] is None
