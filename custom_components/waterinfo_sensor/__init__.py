"""The Waterinfo Sensor integration."""
from __future__ import annotations

from datetime import datetime, timezone
import logging

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from .const import (
    CONF_FETCH_WINDOW,
    CONF_SCAN_INTERVAL,
    CONF_TS_ID,
    DEFAULT_FETCH_WINDOW_HOURS,
    DEFAULT_SCAN_INTERVAL_MIN,
    DEFAULT_TS_ID,
    DOMAIN,
)
from .coordinator import WaterinfoCoordinator
from .waterinfo import WaterinfoError

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.SENSOR]

# Config-entry-only integration: no YAML configuration is supported.
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

SERVICE_BACKFILL = "backfill_statistics"
CONF_START = "start"
CONF_END = "end"
CONF_CONFIG_ENTRY = "config_entry"

BACKFILL_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_START): vol.Any(datetime, str),
        vol.Required(CONF_END): vol.Any(datetime, str),
        vol.Optional(CONF_CONFIG_ENTRY): vol.Any(None, str),
    }
)


def _get_value(entry: ConfigEntry, key: str, default):
    """Read a config value, preferring options over initial data."""
    return entry.options.get(key, entry.data.get(key, default))


async def async_setup(hass: HomeAssistant, config) -> bool:
    """Set up the Waterinfo Sensor integration."""
    _async_register_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Waterinfo Sensor from a config entry."""
    _async_register_services(hass)
    ts_id = str(_get_value(entry, CONF_TS_ID, DEFAULT_TS_ID))
    scan_interval = int(_get_value(entry, CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL_MIN))
    fetch_window = int(_get_value(entry, CONF_FETCH_WINDOW, DEFAULT_FETCH_WINDOW_HOURS))

    coordinator = WaterinfoCoordinator(
        hass,
        ts_id=ts_id,
        scan_interval_minutes=scan_interval,
        fetch_window_hours=fetch_window,
    )
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    entry.async_on_unload(entry.add_update_listener(async_reload_entry))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id)
    return unload_ok


async def async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload the config entry when options change."""
    await hass.config_entries.async_reload(entry.entry_id)


def _async_register_services(hass: HomeAssistant) -> None:
    """Register integration services (idempotent)."""
    if hass.services.has_service(DOMAIN, SERVICE_BACKFILL):
        return

    async def _backfill(call: ServiceCall) -> ServiceResponse:
        start = _coerce_datetime(call.hass, call.data[CONF_START])
        end = _coerce_datetime(call.hass, call.data[CONF_END])
        target_entry_id = call.data.get(CONF_CONFIG_ENTRY)
        coordinators: list[WaterinfoCoordinator] = []
        for entry_id, coordinator in hass.data.get(DOMAIN, {}).items():  # type: ignore[arg-type]
            if target_entry_id and entry_id != target_entry_id:
                continue
            coordinators.append(coordinator)  # type: ignore[arg-type]
        if not coordinators:
            raise HomeAssistantError("No Waterinfo sensor configured for the given entry.")
        results = []
        for coordinator in coordinators:
            try:
                results.append(await coordinator.backfill(start, end))
            except WaterinfoError as err:
                results.append(
                    {"ts_id": coordinator.ts_id, "error": str(err)}
                )
        return {"results": results}

    hass.services.async_register(
        DOMAIN,
        SERVICE_BACKFILL,
        _backfill,
        supports_response=SupportsResponse.OPTIONAL,
        schema=BACKFILL_SCHEMA,
    )


def _coerce_datetime(hass: HomeAssistant, value) -> datetime:
    """Coerce a service argument into an aware UTC datetime.

    Strings are parsed; naive datetimes are treated as HA's configured local
    time, never as UTC.
    """
    if isinstance(value, datetime):
        dt = value
    else:
        dt = dt_util.parse_datetime(str(value))
        if dt is None:
            raise HomeAssistantError(f"Could not parse datetime: {value!r}")
    if dt.tzinfo is None:
        tz = dt_util.get_time_zone(hass.config.time_zone) or dt_util.DEFAULT_TIME_ZONE
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(timezone.utc)
