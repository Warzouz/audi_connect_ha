"""Why a command was refused, in the server's own words.

"HTTP 502" is all the last-command sensor could say. It does not tell a car
that cannot do something from a gateway having a bad minute, and the answer was
in the response body all along.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from aiohttp import ClientResponseError

from custom_components.audiconnect.audi_api import ERROR_DETAIL_MAX, error_detail
from custom_components.audiconnect.audi_connect_account import describe_failure

VIN = "WAUZZZ00000000001"


def _http_error(status: int, detail: str | None = None) -> ClientResponseError:
    error = ClientResponseError(
        SimpleNamespace(real_url=f"https://example.invalid/vehicles/{VIN}/x"),
        (),
        status=status,
        message="Bad Gateway",
    )
    if detail is not None:
        error.audi_detail = detail
    return error


def test_the_gateway_error_fields_are_kept():
    body = json.dumps(
        {
            "error": {
                "message": "Bad Gateway",
                "errorTimeStamp": "2026-11-28T21:34:39Z",
                "info": "Upstream service responded with an unexpected status.",
                "code": 4112,
                "group": 2,
                "retry": True,
            }
        }
    )
    assert error_detail(body) == (
        "Bad Gateway | Upstream service responded with an unexpected status."
        " | code=4112 | group=2 | retry=True"
    )


def test_a_plain_string_error_is_kept():
    assert error_detail('{"error": "capability not available"}') == (
        "capability not available"
    )


def test_plain_text_keeps_its_first_line():
    assert error_detail("upstream timeout\nsecond line") == "upstream timeout"


def test_a_proxy_page_is_not_shown():
    assert error_detail("<html><body>502 Bad Gateway</body></html>") is None


def test_nothing_gives_nothing():
    assert error_detail("") is None
    assert error_detail(None) is None
    assert error_detail("{}") is None
    assert error_detail('{"error": {}}') is None


def test_the_detail_is_cut():
    detail = error_detail(json.dumps({"error": {"message": "x" * 1000}}))
    assert len(detail) == ERROR_DETAIL_MAX


def test_the_failure_shown_carries_the_detail():
    assert describe_failure(_http_error(502, "Bad Gateway | code=4112"), VIN) == (
        "HTTP 502: Bad Gateway | code=4112"
    )


def test_without_a_detail_it_is_the_status_alone():
    assert describe_failure(_http_error(502), VIN) == "HTTP 502"


def test_a_vin_in_the_detail_is_not_shown():
    shown = describe_failure(_http_error(404, f"vehicle {VIN} not found"), VIN)
    assert VIN not in shown
    assert shown == "HTTP 404: vehicle *************0001 not found"
