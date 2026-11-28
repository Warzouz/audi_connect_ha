"""Locking and window heating through the Cariad BFF (API level 1).

Both commands only had the legacy route (rlu_v1 / fs-car climater actions).
On an account whose commands must go through the Cariad BFF, the legacy hosts
answer 401, so the lock entity and the window heating switch did nothing while
climatisation, which already had a level 1 branch, worked.

Contract (path, method, body) follows WeConnect-python, which drives the same
BFF: POST .../vehicles/{vin}/access/lock|unlock with the S-PIN in the body, and
POST .../vehicles/{vin}/windowheating/start|stop with an empty JSON object as
body. Lock was checked on a live A3 Sportback TFSI e (8Y) on 2026-11-28:
accepted, confirmed through pendingrequests, no error. Window heating was first
sent with no body at all and the gateway answered 502 four times out of four on
the same car; the empty object has not been run on a car yet. Unlock was not
run on a car.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from custom_components.audiconnect import audi_services

VIN = "WAUZZZ00000000001"
SPIN = "0000"


class RecordingApi:
    def __init__(self, reply=None):
        self.calls = []
        self.reply = reply

    async def request(self, method, url, data=None, headers=None, **kw):
        self.calls.append(
            {"method": method, "url": url, "data": data, "headers": headers}
        )
        return self.reply


def service(api_level=1, spin=SPIN, reply=None):
    svc = object.__new__(audi_services.AudiService)
    svc._api = RecordingApi(reply)
    svc._bearer_token_json = {"access_token": "x"}
    svc._country = "DE"
    svc._api_level = api_level
    svc._spin = spin
    svc.confirmed = []

    async def confirm(vin, request_id):
        svc.confirmed.append((vin, request_id))

    svc.check_bff_request_succeeded = confirm
    return svc


# --- lock / unlock ----------------------------------------------------------------


@pytest.mark.parametrize(("lock", "action"), [(True, "lock"), (False, "unlock")])
def test_level_1_posts_to_the_access_route(lock, action):
    svc = service()
    asyncio.run(svc.set_vehicle_lock(VIN, lock))
    assert len(svc._api.calls) == 1
    call = svc._api.calls[0]
    assert call["method"] == "POST"
    assert call["url"] == (
        f"https://emea.bff.cariad.digital/vehicle/v1/vehicles/{VIN}/access/{action}"
    )


def test_level_1_sends_the_spin_and_the_bearer_token():
    svc = service()
    asyncio.run(svc.set_vehicle_lock(VIN, True))
    call = svc._api.calls[0]
    assert json.loads(call["data"]) == {"spin": SPIN}
    assert call["headers"]["Authorization"] == "Bearer x"


def test_level_1_uppercases_the_vin():
    svc = service()
    asyncio.run(svc.set_vehicle_lock(VIN.lower(), True))
    assert f"/vehicles/{VIN}/access/lock" in svc._api.calls[0]["url"]


@pytest.mark.parametrize("spin", [None, ""])
def test_level_1_without_a_spin_sends_nothing(spin):
    svc = service(spin=spin)
    with pytest.raises(Exception, match="S-PIN"):
        asyncio.run(svc.set_vehicle_lock(VIN, True))
    assert svc._api.calls == []


def test_level_1_waits_for_the_car_when_a_request_id_comes_back():
    svc = service(reply={"data": {"requestID": "abc"}})
    asyncio.run(svc.set_vehicle_lock(VIN, True))
    assert svc.confirmed == [(VIN, "abc")]


def test_level_1_without_a_request_id_does_not_poll():
    svc = service(reply=None)
    asyncio.run(svc.set_vehicle_lock(VIN, True))
    assert svc.confirmed == []


def test_level_0_still_takes_the_legacy_route():
    svc = service(api_level=0)

    class Legacy(Exception):
        pass

    async def security_token(vin, action):
        raise Legacy(action)

    svc._get_security_token = security_token
    with pytest.raises(Legacy, match="rlu_v1/operations/LOCK"):
        asyncio.run(svc.set_vehicle_lock(VIN, True))
    assert svc._api.calls == []


# --- window heating ---------------------------------------------------------------


@pytest.mark.parametrize(("start", "action"), [(True, "start"), (False, "stop")])
def test_window_heating_level_1_posts_an_empty_json_object(start, action):
    """No body at all is answered 502 by the gateway."""
    svc = service()
    asyncio.run(svc.set_window_heating(VIN, start))
    assert len(svc._api.calls) == 1
    call = svc._api.calls[0]
    assert call["method"] == "POST"
    assert call["url"] == (
        "https://emea.bff.cariad.digital/vehicle/v1/vehicles/"
        f"{VIN}/windowheating/{action}"
    )
    assert json.loads(call["data"]) == {}
    assert call["headers"]["Authorization"] == "Bearer x"
    assert call["headers"]["Content-Type"] == "application/json"


def test_window_heating_uses_the_north_american_host_for_us_accounts():
    svc = service()
    svc._country = "US"
    asyncio.run(svc.set_window_heating(VIN, True))
    assert svc._api.calls[0]["url"].startswith("https://na.bff.cariad.digital/")
