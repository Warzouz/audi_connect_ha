"""Commands on an account that can only use the Cariad BFF.

Found on a live A3 Sportback TFSI e (8Y), Auth0 login, 2026-11-28. The entry
had been created with the form's default API level 0 and every command came
back 401 from the legacy hosts, while polling worked. Four things follow:

* an Auth0 session uses level 1 whatever the entry says, because its token is
  not valid anywhere else;
* the legacy "start_climatisation" action works on level 1 instead of raising,
  and sends the car's own settings back as the body;
* stopping climatisation is confirmed against the car, like starting it;
* window heating is confirmed the same way.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from custom_components.audiconnect import audi_services
from custom_components.audiconnect.audi_services import AudiService

VIN = "WAUZZZ00000000001"
REQ = "a769422d-cb80-45a0-94f7-a2c5ea2514a9"

STORED = {
    "targetTemperature_C": 21.5,
    "windowHeatingEnabled": True,
    "zoneFrontLeftEnabled": True,
}
SETTINGS = {"climatisation": {"climatisationSettings": {"value": STORED}}}


class _API:
    """A requestID for every command, then the given pendingrequests states."""

    def __init__(self, statuses: list[str]) -> None:
        self.statuses = list(statuses)
        self.polls = 0
        self.commands: list[dict] = []

    def use_token(self, token) -> None:
        pass

    def set_xclient_id(self, xclient_id) -> None:
        pass

    async def get(self, url, **kwargs):
        return SETTINGS

    async def request(self, method, url, headers=None, data=None, **kwargs):
        if url.endswith("/pendingrequests"):
            status = self.statuses[min(self.polls, len(self.statuses) - 1)]
            self.polls += 1
            return {"data": [{"id": REQ, "status": status}]}
        self.commands.append({"method": method, "url": url, "data": data})
        return {"data": {"requestID": REQ}}


def _service(statuses: list[str], api_level: int = 1) -> tuple[AudiService, _API]:
    api = _API(statuses)
    service = AudiService(api, "DE", None, api_level)
    service._bearer_token_json = {"access_token": "t"}
    return service, api


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch):
    async def _sleep(_seconds):
        return None

    monkeypatch.setattr(audi_services.asyncio, "sleep", _sleep)


# --- Auth0 sessions ---------------------------------------------------------------


def test_an_auth0_session_uses_level_1_even_when_the_entry_says_0():
    service, _api = _service(["successful"], api_level=0)
    service._set_auth0_session({"access_token": "t"})
    assert service._api_level == 1


def test_an_auth0_session_leaves_level_1_alone():
    service, _api = _service(["successful"], api_level=1)
    service._set_auth0_session({"access_token": "t"})
    assert service._api_level == 1


def test_a_password_session_keeps_the_configured_level():
    """Only the Auth0 login is known to be unusable on the legacy hosts."""
    service, _api = _service(["successful"], api_level=0)
    assert service._api_level == 0


def test_after_an_auth0_login_a_level_0_entry_locks_through_the_bff():
    """The live failure, end to end: this used to go to rlu_v1 and get 401."""
    service, api = _service(["successful"], api_level=0)
    service._spin = "0000"
    service._set_auth0_session({"access_token": "t"})
    asyncio.run(service.set_vehicle_lock(VIN, True))
    assert api.commands[0]["url"].endswith(f"/vehicles/{VIN}/access/lock")


# --- the legacy start action ------------------------------------------------------


def test_the_legacy_start_works_on_level_1():
    service, api = _service(["successful"])
    asyncio.run(service.set_climatisation(VIN, True))
    assert api.commands[0]["url"].endswith(f"/vehicles/{VIN}/climatisation/start")


def test_the_legacy_start_sends_the_cars_own_settings_untouched():
    """Never an empty body, which some cars accept and then ignore, and never a
    rounded temperature: nobody asked for it to change."""
    service, api = _service(["successful"])
    asyncio.run(service.set_climatisation(VIN, True))
    body = json.loads(api.commands[0]["data"])
    assert body["targetTemperature"] == 21.5
    assert body["windowHeatingEnabled"] is True
    assert body["zoneFrontLeftEnabled"] is True


def test_the_legacy_start_is_confirmed_against_the_car():
    service, _api = _service(["in_progress", "timeout"])
    with pytest.raises(Exception, match="rejected by the vehicle"):
        asyncio.run(service.set_climatisation(VIN, True))


def test_the_legacy_start_still_raises_on_level_0():
    service, api = _service(["successful"], api_level=0)
    with pytest.raises(NotImplementedError):
        asyncio.run(service.set_climatisation(VIN, True))
    assert api.commands == []


def test_start_climate_control_with_no_settings_still_sends_no_body():
    """resend_stored_settings is opt-in: the documented no-settings start, which
    the Q6 e-tron needs, is unchanged."""
    service, api = _service(["successful"])
    asyncio.run(service.start_climate_control(VIN))
    assert api.commands[0]["data"] is None


# --- stopping climatisation -------------------------------------------------------


def test_a_stop_the_car_accepts_returns_normally():
    service, api = _service(["in_progress", "successful"])
    asyncio.run(service.set_climatisation(VIN, False))
    assert api.commands[0]["url"].endswith(f"/vehicles/{VIN}/climatisation/stop")
    assert api.polls == 2


def test_a_stop_the_car_rejects_raises():
    service, _api = _service(["failed"])
    with pytest.raises(Exception, match="Climatisation stop"):
        asyncio.run(service.set_climatisation(VIN, False))


def test_a_stop_still_in_progress_is_not_reported_as_failure():
    service, api = _service(["in_progress"])
    asyncio.run(service.set_climatisation(VIN, False))  # must not raise
    assert api.polls == audi_services.CHARGING_CONFIRM_ATTEMPTS


# --- window heating ---------------------------------------------------------------


def test_window_heating_the_car_rejects_raises():
    service, _api = _service(["failed"])
    with pytest.raises(Exception, match="Window heating start"):
        asyncio.run(service.set_window_heating(VIN, True))


def test_window_heating_the_car_accepts_returns_normally():
    service, api = _service(["successful"])
    asyncio.run(service.set_window_heating(VIN, False))
    assert api.commands[0]["url"].endswith(f"/vehicles/{VIN}/windowheating/stop")
    assert api.polls == 1
