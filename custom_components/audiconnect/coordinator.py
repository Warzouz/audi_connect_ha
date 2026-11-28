from __future__ import annotations

import logging
from collections.abc import Iterable
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .audi_account import AudiAccount
from .const import (
    CONF_ADAPTIVE_POLLING,
    CONF_SCAN_INTERVAL,
    DEFAULT_ADAPTIVE_POLLING,
    DEFAULT_UPDATE_INTERVAL,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

# While something is happening to the car (charging, climatising, driving) the
# numbers people look at change within minutes, and a 15-minute-old reading is
# the complaint. While it sits parked overnight nothing changes at all.
ACTIVE_POLL_MINUTES = 5
QUIET_POLL_MINUTES = 60
# Local hours, start inclusive and end exclusive, wrapping midnight.
QUIET_HOURS = (23, 6)
# Below this many remaining calls the faster polling is not worth what it
# costs: commands draw on the same allowance.
LOW_CALL_ALLOWANCE = 15

# Failed polls in a row before the problem is raised as a repair. One or two
# are ordinary: Audi's gateway answers 502 a few times a day.
FAILED_POLLS_BEFORE_ISSUE = 3

_CLIMATISATION_IDLE = frozenset({"off", "invalid", "unsupported", "error", ""})


def _is_charging(vehicle: Any) -> bool:
    state = getattr(vehicle, "charging_state", None)
    return isinstance(state, str) and state.lower() == "charging"


def _is_climatising(vehicle: Any) -> bool:
    state = getattr(vehicle, "climatisation_state", None)
    if isinstance(state, str) and state.lower() not in _CLIMATISATION_IDLE:
        return True
    return getattr(vehicle, "window_heating_active", None) is True


def vehicle_is_active(vehicle: Any) -> bool:
    """Whether this car's readings are changing right now."""
    return (
        _is_charging(vehicle)
        or _is_climatising(vehicle)
        or getattr(vehicle, "is_moving", None) is True
    )


def _in_quiet_hours(hour: int) -> bool:
    start, end = QUIET_HOURS
    return hour >= start or hour < end


def poll_interval_minutes(
    base: int,
    vehicles: Iterable[Any],
    hour: int,
    remaining_calls: int | None,
) -> int:
    """How long to wait before the next poll, given what the cars are doing.

    ``base`` is the interval the user configured. It is shortened while any car
    is active and lengthened overnight while all of them are idle, and
    otherwise left alone. Never shortened when the call allowance is low.
    """
    vehicles = list(vehicles)
    if any(vehicle_is_active(v) for v in vehicles):
        if remaining_calls is not None and remaining_calls < LOW_CALL_ALLOWANCE:
            return base
        return min(base, ACTIVE_POLL_MINUTES)
    if vehicles and _in_quiet_hours(hour):
        return max(base, QUIET_POLL_MINUTES)
    return base


class AudiDataUpdateCoordinator(DataUpdateCoordinator[list[Any]]):
    """Coordinator for audi cloud polling."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        account: AudiAccount,
        config_entry: ConfigEntry,
        scan_interval: int,
        adaptive: bool = DEFAULT_ADAPTIVE_POLLING,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            config_entry=config_entry,
            update_interval=timedelta(minutes=scan_interval),
        )
        self.account = account
        self.base_interval = scan_interval
        self.adaptive = adaptive
        self.failed_updates = 0

    @property
    def _issue_id(self) -> str:
        return f"polling_failed_{self.config_entry.entry_id}"

    def _vehicles(self) -> list[Any]:
        return [
            cv.vehicle
            for cv in getattr(self.account, "config_vehicles", [])
            if getattr(cv, "vehicle", None) is not None
        ]

    def _remaining_calls(self) -> int | None:
        try:
            return self.account.connection._audi_service._api.vcf_remaining_calls
        except AttributeError:
            return None

    def _retune(self) -> None:
        """Set the wait before the next poll from what the cars are doing."""
        if not self.adaptive:
            return
        minutes = poll_interval_minutes(
            self.base_interval,
            self._vehicles(),
            dt_util.now().hour,
            self._remaining_calls(),
        )
        interval = timedelta(minutes=minutes)
        if interval != self.update_interval:
            _LOGGER.debug("Polling every %s minutes from now", minutes)
            self.update_interval = interval

    def _stale_polls(self) -> int:
        """Polls in a row that brought no status report, for the worst car.

        A poll can "succeed" as far as the coordinator is concerned while the
        one request that matters keeps failing, and the entities then go on
        showing the last good values as if they were current.
        """
        return max(
            (getattr(v, "failed_polls", 0) or 0 for v in self._vehicles()), default=0
        )

    def _report_health(self, error: str | None) -> None:
        failures = max(self.failed_updates, self._stale_polls())
        if failures >= FAILED_POLLS_BEFORE_ISSUE:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                self._issue_id,
                is_fixable=False,
                is_persistent=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="polling_failed",
                translation_placeholders={
                    "count": str(failures),
                    "error": error or "no status report",
                },
            )
        elif failures == 0:
            ir.async_delete_issue(self.hass, DOMAIN, self._issue_id)

    async def _async_update_data(self) -> list[Any]:
        try:
            data = await self.account.async_refresh_data()
        except (ConfigEntryAuthFailed, ConfigEntryNotReady):
            # Let Home Assistant handle reauth / retry-setup instead of masking
            # these as a generic update failure.
            raise
        except Exception as err:
            self.failed_updates += 1
            self._report_health(str(err))
            raise UpdateFailed(str(err)) from err

        self.failed_updates = 0
        self._report_health(None)
        self._retune()
        return data

    @classmethod
    def from_entry(
        cls,
        hass: HomeAssistant,
        account: AudiAccount,
        config_entry: ConfigEntry,
    ) -> AudiDataUpdateCoordinator:
        scan_interval = config_entry.options.get(
            CONF_SCAN_INTERVAL,
            config_entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_UPDATE_INTERVAL),
        )
        adaptive = config_entry.options.get(
            CONF_ADAPTIVE_POLLING, DEFAULT_ADAPTIVE_POLLING
        )
        return cls(hass, account, config_entry, scan_interval, adaptive)


__all__ = [
    "ACTIVE_POLL_MINUTES",
    "QUIET_POLL_MINUTES",
    "AudiDataUpdateCoordinator",
    "poll_interval_minutes",
    "vehicle_is_active",
]
