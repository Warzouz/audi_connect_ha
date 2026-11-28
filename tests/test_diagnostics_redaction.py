"""The diagnostics download is made to be attached to an issue, so it must not
say whose car this is or where it is parked."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from custom_components.audiconnect.audi_connect_account import AudiConnectVehicle
from custom_components.audiconnect.diagnostics import (
    REDACTED,
    async_get_config_entry_diagnostics,
    redact,
)
from custom_components.audiconnect.preheat import PreheatSchedule

VIN = "WAUZZZ00000000001"


def test_named_secrets_are_removed():
    data = {
        "password": "hunter2",
        "spin": "1234",
        "refresh_token": "auth0:abc",
        "username": "someone@example.com",
        "region": "DE",
    }
    assert redact(data) == {
        "password": REDACTED,
        "spin": REDACTED,
        "refresh_token": REDACTED,
        "username": REDACTED,
        "region": "DE",
    }


def test_where_the_car_is_never_leaves():
    data = {
        "parking": {"lat": 48.1, "lon": 2.3, "carCoordinate": {"x": 1}},
        "profiles": [{"name": "Home", "address": "1 rue X", "targetSoc": 80}],
        "windowLocation": "front",
    }
    out = redact(data)
    assert out["parking"] == {
        "lat": REDACTED,
        "lon": REDACTED,
        "carCoordinate": REDACTED,
    }
    assert out["profiles"] == [{"name": REDACTED, "address": REDACTED, "targetSoc": 80}]
    # Which window is heated is not a location worth hiding.
    assert out["windowLocation"] == "front"


def test_the_vin_is_removed_wherever_it_hides():
    data = {
        "error": f"GET https://example.invalid/vehicles/{VIN}/status failed",
        "nested": [f"lock for {VIN.lower()} rejected"],
    }
    text = json.dumps(redact(data, (VIN,)))
    assert VIN not in text and VIN.lower() not in text


def test_what_is_useful_is_kept():
    data = {"windowHeatingState": "invalid", "count": 3, "ok": True, "none": None}
    assert redact(data) == data


class _Preheat:
    def schedule(self, vin):
        return PreheatSchedule(armed=True)

    def next_start(self, vin):
        return datetime(2026, 11, 29, 6, 15, tzinfo=UTC)


def test_the_download_as_a_whole_is_clean_and_serialisable():
    service = SimpleNamespace(uses_auth0=True)
    vehicle = AudiConnectVehicle(
        service,
        SimpleNamespace(
            vin=VIN,
            title="Ma voiture",
            model="Audi A3",
            model_year="2024",
            model_family="A3",
            csid="secret-csid",
        ),
    )
    vehicle._vehicle.state.update(
        {"windowHeatingState": "invalid", "warningLights": []}
    )
    vehicle.raw_status = {
        "climatisation": {"captured": datetime(2026, 11, 28, tzinfo=UTC)},
        "note": f"status of {VIN}",
    }
    coordinator = SimpleNamespace(
        update_interval=timedelta(minutes=15),
        base_interval=15,
        adaptive=True,
        last_update_success=True,
        failed_updates=0,
        _remaining_calls=lambda: 47,
    )
    entry = SimpleNamespace(
        version=3,
        data={"refresh_token": "auth0:abc", "spin": "1234", "region": "DE"},
        options={"filter_vins": "WAU1,WAU2", "scan_interval": 15},
        runtime_data=SimpleNamespace(
            coordinator=coordinator,
            account=SimpleNamespace(config_vehicles=[SimpleNamespace(vehicle=vehicle)]),
            preheat=_Preheat(),
        ),
    )
    result = asyncio.run(async_get_config_entry_diagnostics(None, entry))
    text = json.dumps(result)
    for secret in (VIN, VIN.lower(), "auth0:abc", "1234", "WAU1", "secret-csid"):
        assert secret not in text
    assert result["polling"]["remaining_calls"] == 47
    assert result["vehicles"][0]["window_heating_state"] == "invalid"
    assert result["vehicles"][0]["model"] == "Audi A3"
    assert result["scheduled_preheat"][0]["armed"] is True
