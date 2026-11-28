"""Trip statistics for accounts signed in the new way.

The integration switched them off for every Auth0 login, because the old
tripstatistics server refuses that token. The same numbers are on the server
the rest of the data comes from.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from aiohttp import ClientResponseError

from custom_components.audiconnect.audi_connect_account import (
    TRIP_MAX_REFUSALS,
    AudiConnectVehicle,
    trip_from_bff,
)

VIN = "WAUZZZ00000000001"

TRIP = {
    "id": "42",
    "tripEndTimestamp": "2026-11-28T15:20:00Z",
    "tripType": "shortTerm",
    "vehicleType": "hybrid",
    "mileage_km": 23,
    "startMileage_km": 15951,
    "overallMileage_km": 15974,
    "travelTime": 31,
    "averageFuelConsumption": 4.1,
    "averageElectricConsumption": 12.3,
    "averageSpeed_kmph": 44,
    "averageAuxConsumption": 0.9,
    "averageRecuperation": 2.2,
}


def _http(status: int) -> ClientResponseError:
    return ClientResponseError(request_info=None, history=(), status=status)


class _Service:
    uses_auth0 = True

    def __init__(self, answers: dict) -> None:
        self.answers = answers
        self.asked: list[str] = []

    async def get_last_trip(self, vin, kind):
        self.asked.append(kind)
        answer = self.answers.get(kind)
        if isinstance(answer, BaseException):
            raise answer
        return answer


def _vehicle(answers: dict, mileage=15974) -> tuple[AudiConnectVehicle, _Service]:
    service = _Service(answers)
    vehicle = AudiConnectVehicle(service, SimpleNamespace(vin=VIN))
    vehicle._vehicle.fields["UTC_TIME_AND_KILOMETER_STATUS"] = mileage
    return vehicle, service


def test_the_trip_is_put_in_the_shape_the_sensors_read():
    trip = trip_from_bff(TRIP)
    assert trip["mileage"] == 23
    assert trip["traveltime"] == 31
    assert trip["averageSpeed"] == 44
    # Not divided by ten: unlike the old server, this one sends the value.
    assert trip["averageFuelConsumption"] == 4.1
    assert trip["averageElectricEngineConsumption"] == 12.3
    assert trip["overallMileage"] == 15974
    assert trip["timestamp"] == "2026-11-28T15:20:00Z"


def test_an_auth0_account_reads_its_trips():
    vehicle, service = _vehicle({"shortTerm": TRIP, "longTerm": TRIP, "cyclic": None})
    asyncio.run(vehicle.update_vehicle_trips())
    assert service.asked == ["shortTerm", "longTerm", "cyclic"]
    assert vehicle._vehicle.state["shortterm_current"]["mileage"] == 23
    assert vehicle._vehicle.state["longterm_current"]["mileage"] == 23
    assert "cyclic_current" not in vehicle._vehicle.state


def test_trips_are_not_asked_for_again_while_the_car_has_not_moved():
    """Three requests a poll for numbers that only change when it is driven."""
    vehicle, service = _vehicle({"shortTerm": TRIP, "longTerm": TRIP, "cyclic": TRIP})
    asyncio.run(vehicle.update_vehicle_trips())
    asyncio.run(vehicle.update_vehicle_trips())
    assert len(service.asked) == 3


def test_they_are_read_again_once_the_odometer_moves():
    vehicle, service = _vehicle({"shortTerm": TRIP, "longTerm": TRIP, "cyclic": TRIP})
    asyncio.run(vehicle.update_vehicle_trips())
    vehicle._vehicle.fields["UTC_TIME_AND_KILOMETER_STATUS"] = 15990
    asyncio.run(vehicle.update_vehicle_trips())
    assert len(service.asked) == 6


def test_a_statistic_the_car_does_not_have_is_asked_for_once():
    vehicle, service = _vehicle(
        {"shortTerm": TRIP, "longTerm": TRIP, "cyclic": _http(404)}
    )
    asyncio.run(vehicle.update_vehicle_trips())
    vehicle._vehicle.fields["UTC_TIME_AND_KILOMETER_STATUS"] = 15990
    asyncio.run(vehicle.update_vehicle_trips())
    assert service.asked.count("cyclic") == 1
    assert service.asked.count("shortTerm") == 2
    assert vehicle.support_trip_data is True


def test_a_car_refused_every_time_is_left_alone():
    vehicle, service = _vehicle({"shortTerm": _http(403)})
    for step in range(TRIP_MAX_REFUSALS + 2):
        vehicle._vehicle.fields["UTC_TIME_AND_KILOMETER_STATUS"] = 16000 + step
        asyncio.run(vehicle.update_vehicle_trips())
    assert len(service.asked) == TRIP_MAX_REFUSALS
    assert vehicle.support_trip_data is False


def test_a_car_that_says_it_has_no_trip_statistics_is_not_asked():
    vehicle, service = _vehicle({"shortTerm": TRIP})
    vehicle._vehicle.state["userCapabilities"] = ["climatisation", "access"]
    asyncio.run(vehicle.update_vehicle_trips())
    assert service.asked == []


def test_a_gateway_error_changes_nothing_and_is_tried_again():
    vehicle, service = _vehicle({"shortTerm": _http(502)})
    asyncio.run(vehicle.update_vehicle_trips())
    asyncio.run(vehicle.update_vehicle_trips())
    assert service.asked == ["shortTerm", "shortTerm"]
    assert vehicle.support_trip_data is True
