from __future__ import annotations

import inspect
import logging
from datetime import datetime, UTC
from functools import reduce
from typing import Any

_LOGGER = logging.getLogger(__name__)


def get_attr(dictionary: dict[str, Any], keys: str, default: Any = None) -> Any:
    return reduce(
        lambda d, key: d.get(key, default) if isinstance(d, dict) else default,
        keys.split("."),
        dictionary,
    )


def to_byte_array(hexString: str) -> list[int]:
    result = []
    for i in range(0, len(hexString), 2):
        result.append(int(hexString[i : i + 2], 16))

    return result


def log_exception(exception: Exception, message: str) -> None:
    err = message + ": " + str(exception).rstrip("\n")
    _LOGGER.error(err)


def describe_command_failure(connection: Any, vin: str) -> str:
    """Why the last command to this vehicle failed, as one clause.

    Tolerant of a connection that cannot say (an older or a stand-in object):
    the caller is in the middle of raising an error and must not trip over a
    second one.
    """
    describe = getattr(connection, "last_command_failure", None)
    reason = describe(vin) if callable(describe) else None
    if inspect.iscoroutine(reason):
        reason.close()
        reason = None
    return reason if isinstance(reason, str) else "see the log for details"


def parse_int(val: Any) -> int | None:
    try:
        return int(val)
    except (ValueError, TypeError):
        return None


def parse_float(val: Any) -> float | None:
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


def parse_datetime(time_value: Any) -> datetime | None:
    """Converts timestamp to datetime object if it's a string, or returns it directly if already datetime."""
    if isinstance(time_value, datetime):
        return time_value  # Return the datetime object directly if already datetime
    elif isinstance(time_value, str):
        formats = [
            "%Y-%m-%d %H:%M:%S%z",  # Format: 2024-04-12 05:56:17+00:00
            "%Y-%m-%dT%H:%M:%S.%fZ",  # Format: 2024-04-12T05:56:13.025Z
        ]
        for fmt in formats:
            try:
                return datetime.strptime(time_value, fmt).replace(tzinfo=UTC)
            except ValueError:
                continue
        # Anything else ISO 8601 (the BFF trip timestamps, for one). A value
        # with no offset is taken as UTC, like the formats above.
        try:
            parsed = datetime.fromisoformat(time_value)
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return None


__all__ = [
    "describe_command_failure",
    "get_attr",
    "log_exception",
    "parse_datetime",
    "parse_float",
    "parse_int",
    "to_byte_array",
]
