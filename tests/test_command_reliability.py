"""Commands: one at a time, one more try when nobody answers, and a result.

Found on a live A3 Sportback TFSI e, 2026-11-28: two lock commands a minute
apart, the first confirmed in 15 s, the second "Request timed out". Nothing in
Home Assistant showed the difference. The button looked the same both times,
the service call succeeded both times, and the only trace of the failure was a
line in the log.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from aiohttp import ClientResponseError
from homeassistant.exceptions import HomeAssistantError

from custom_components.audiconnect import audi_connect_account
from custom_components.audiconnect.audi_account import AudiAccount
from custom_components.audiconnect.audi_connect_account import (
    COMMAND_NO_RESPONSE,
    COMMAND_RATE_LIMITED,
    COMMAND_REFUSED,
    COMMAND_REJECTED,
    COMMAND_SUCCESS,
    COMMAND_UNCONFIRMED,
    AudiConnectAccount,
    AudiConnectVehicle,
    classify_command_failure,
)
from custom_components.audiconnect.audi_services import (
    AudiCommandNoResponse,
    AudiCommandRejected,
)

VIN = "wauzzz00000000001"


def _http(status: int) -> ClientResponseError:
    return ClientResponseError(request_info=None, history=(), status=status)


class _Service:
    """Answers each command with the next outcome in the list."""

    _spin = "0000"
    uses_auth0 = True

    def __init__(self, outcomes: list) -> None:
        self.outcomes = list(outcomes)
        self.sent: list[str] = []
        self.last_request_confirmed = None
        self.running = 0
        self.max_running = 0

    async def _answer(self, name: str) -> None:
        self.sent.append(name)
        self.running += 1
        self.max_running = max(self.max_running, self.running)
        try:
            await asyncio.sleep(0)
            outcome = self.outcomes.pop(0) if self.outcomes else True
            if isinstance(outcome, BaseException):
                raise outcome
            self.last_request_confirmed = outcome
        finally:
            self.running -= 1

    async def set_vehicle_lock(self, vin, lock):
        await self._answer("lock" if lock else "unlock")

    async def set_climatisation(self, vin, start):
        await self._answer("start_climatisation" if start else "stop_climatisation")

    async def set_window_heating(self, vin, start):
        await self._answer("start_window_heating" if start else "stop_window_heating")

    async def start_engine(self, vin):
        await self._answer("start_engine")


def _account(outcomes: list) -> tuple[AudiConnectAccount, _Service]:
    account = AudiConnectAccount(None, "DE", "0000", 1)
    service = _Service(outcomes)
    account._audi_service = service
    account._loggedin = True
    vehicle = AudiConnectVehicle(service, SimpleNamespace(vin=VIN.upper()))
    account._vehicles.append(vehicle)
    return account, service


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch):
    real_sleep = asyncio.sleep

    async def _sleep(_seconds):
        await real_sleep(0)

    monkeypatch.setattr(audi_connect_account.asyncio, "sleep", _sleep)


# --- one more try ---------------------------------------------------------------


def test_a_lock_nobody_answered_is_sent_once_more():
    """The live failure. The second try is the one that locks the car."""
    account, service = _account([AudiCommandNoResponse("Request x timed out"), True])
    assert asyncio.run(account.set_vehicle_lock(VIN, True)) is True
    assert service.sent == ["lock", "lock"]
    result = account.last_command(VIN)
    assert result["status"] == COMMAND_SUCCESS
    assert result["attempts"] == 2


def test_it_stops_after_one_more_try():
    account, service = _account(
        [AudiCommandNoResponse("a"), AudiCommandNoResponse("b"), True]
    )
    assert asyncio.run(account.set_vehicle_lock(VIN, True)) is False
    assert service.sent == ["lock", "lock"]
    assert account.last_command(VIN)["status"] == COMMAND_NO_RESPONSE


def test_a_refusal_by_the_car_is_not_sent_again():
    """The car answered. Asking again is asking the same question."""
    account, service = _account([AudiCommandRejected("status fail"), True])
    assert asyncio.run(account.set_vehicle_lock(VIN, True)) is False
    assert service.sent == ["lock"]
    assert account.last_command(VIN)["status"] == COMMAND_REJECTED


def test_an_unanswered_unlock_is_not_sent_again():
    """It may still arrive. A second one is not this integration's call."""
    account, service = _account([AudiCommandNoResponse("timed out"), True])
    assert asyncio.run(account.set_vehicle_lock(VIN, False)) is False
    assert service.sent == ["unlock"]


def test_an_unanswered_engine_start_is_not_sent_again():
    account, service = _account([AudiCommandNoResponse("timed out"), True])
    assert not asyncio.run(account.start_engine(VIN))
    assert service.sent == ["start_engine"]


def test_a_rate_limit_is_not_hammered():
    account, service = _account([_http(429), True])
    assert asyncio.run(account.set_vehicle_lock(VIN, True)) is False
    assert service.sent == ["lock"]
    assert account.last_command(VIN)["status"] == COMMAND_RATE_LIMITED


# --- what it reports ------------------------------------------------------------


def test_accepted_but_not_confirmed_is_its_own_answer():
    """Not a failure, and not the same as the car having done it."""
    account, _service = _account([False])
    assert asyncio.run(account.set_vehicle_window_heating(VIN, True)) is True
    assert account.last_command(VIN)["status"] == COMMAND_UNCONFIRMED


def test_the_result_reaches_the_vehicle_the_sensor_reads():
    account, _service = _account([AudiCommandRejected("no")])
    asyncio.run(account.set_vehicle_climatisation(VIN, False))
    vehicle = account.vehicles[0]
    assert vehicle.last_command == COMMAND_REJECTED
    assert vehicle.last_command_details["action"] == "stop_climatisation"
    assert vehicle.last_command_details["message"] == "no"


def test_the_recorded_message_does_not_carry_the_vin():
    """It ends up in an entity attribute, so in the recorder and on dashboards."""
    account, _service = _account(
        [AudiCommandRejected(f"Lock for {VIN.upper()} was rejected by the vehicle")]
    )
    asyncio.run(account.set_vehicle_lock(VIN, True))
    message = account.last_command(VIN)["message"]
    assert VIN.upper() not in message and VIN not in message
    assert message.endswith("0001 was rejected by the vehicle")


def test_an_http_failure_is_recorded_without_its_url():
    account, _service = _account([_http(403)])
    asyncio.run(account.set_vehicle_lock(VIN, True))
    assert account.last_command(VIN)["message"] == "HTTP 403"


def test_the_failure_is_put_in_words():
    account, _service = _account(
        [AudiCommandNoResponse("a"), AudiCommandNoResponse("b")]
    )
    asyncio.run(account.set_vehicle_lock(VIN, True))
    assert account.last_command_failure(VIN) == (
        "the vehicle did not answer after 2 attempts"
    )


@pytest.mark.parametrize(
    ("exception", "expected"),
    [
        (AudiCommandNoResponse("x"), COMMAND_NO_RESPONSE),
        (AudiCommandRejected("x"), COMMAND_REJECTED),
        (TimeoutError("x"), COMMAND_NO_RESPONSE),
        (_http(502), COMMAND_NO_RESPONSE),
        (_http(429), COMMAND_RATE_LIMITED),
        (_http(401), COMMAND_REFUSED),
        (_http(403), COMMAND_REFUSED),
    ],
)
def test_failures_are_told_apart(exception, expected):
    assert classify_command_failure(exception) == expected


# --- one at a time --------------------------------------------------------------


def test_two_commands_do_not_reach_the_car_together():
    account, service = _account([True, True])

    async def both():
        await asyncio.gather(
            account.set_vehicle_lock(VIN, True),
            account.set_vehicle_climatisation(VIN, True),
        )

    asyncio.run(both())
    assert sorted(service.sent) == ["lock", "start_climatisation"]
    assert service.max_running == 1


# --- the service call -----------------------------------------------------------


def _service_call(action: str) -> SimpleNamespace:
    return SimpleNamespace(data={"action": action})


def test_the_service_fails_when_the_car_did_not_act():
    """It used to return normally, so an automation could not tell."""
    connection, _service = _account(
        [AudiCommandNoResponse("a"), AudiCommandNoResponse("b")]
    )
    wrapper = AudiAccount.__new__(AudiAccount)
    wrapper.connection = connection
    with pytest.raises(HomeAssistantError, match="did not answer after 2 attempts"):
        asyncio.run(wrapper.execute_vehicle_action(VIN, _service_call("lock")))


def test_the_service_returns_normally_when_the_car_acted():
    connection, service = _account([True])
    wrapper = AudiAccount.__new__(AudiAccount)
    wrapper.connection = connection
    asyncio.run(wrapper.execute_vehicle_action(VIN, _service_call("lock")))
    assert service.sent == ["lock"]
