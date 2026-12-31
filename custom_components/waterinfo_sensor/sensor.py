"""Sensor platform for the Waterinfo Sensor integration."""
from __future__ import annotations

from datetime import datetime
import logging
from typing import Any

from zoneinfo import ZoneInfo

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_LATITUDE, ATTR_LONGITUDE, EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import (
    ATTR_INTERPOLATION_TYPE,
    ATTR_LAST_UPDATED,
    ATTR_PARAMETER_NAME,
    ATTR_QUALITY_CODE,
    ATTR_QUALITY_CODE_DESCRIPTION,
    ATTR_QUALITY_CODE_NAME,
    ATTR_STATION_NAME,
    ATTR_STATION_NO,
    ATTR_TIMESTAMP,
    ATTR_TS_ID,
    ATTR_TS_NAME,
    ATTR_TS_SHORTNAME,
    ATTR_UNIT_NAME,
    ATTR_STATISTIC_ID,
    CONF_TIMEZONE,
    CONF_TS_ID,
    DEFAULT_TIMEZONE,
    DEFAULT_TS_ID,
    DOMAIN,
)
from .coordinator import WaterinfoCoordinator

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Waterinfo sensor from a config entry."""
    coordinator: WaterinfoCoordinator = hass.data[DOMAIN][entry.entry_id]
    # Resolve the display timezone once, off the event loop: loading a zone
    # reads from disk, which must not happen on every coordinator update.
    # Options changes reload the entry, so this stays current.
    tz_name = entry.options.get(
        CONF_TIMEZONE, entry.data.get(CONF_TIMEZONE, DEFAULT_TIMEZONE)
    )
    tz = await dt_util.async_get_time_zone(tz_name)
    if tz is None:
        _LOGGER.warning(
            "Unknown timezone %r, falling back to %s", tz_name, DEFAULT_TIMEZONE
        )
        tz = await dt_util.async_get_time_zone(DEFAULT_TIMEZONE)
    async_add_entities(
        [
            WaterinfoSensor(coordinator, entry, tz),
            WaterinfoLastPublishedSensor(coordinator, entry),
        ]
    )


def _attribution(metadata: dict[str, Any]) -> str:
    """Build an attribution string from the station's owner / provider."""
    owner = metadata.get("data_owner") or ""
    provider = metadata.get("data_provider") or ""
    if owner and provider and owner != provider:
        source = f"{owner} via {provider}"
    else:
        source = owner or provider or "VMM"
    return f"Data provided by {source} (waterinfo.be)"


class WaterinfoSensor(CoordinatorEntity[WaterinfoCoordinator], SensorEntity):
    """Representation of a Waterinfo measurement sensor."""

    _attr_has_entity_name = False

    def __init__(
        self, coordinator: WaterinfoCoordinator, entry: ConfigEntry, tz: ZoneInfo
    ) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._tz = tz
        self._attr_unique_id = f"{entry.entry_id}_value"
        self._attr_name = entry.title
        # No state_class: long-term statistics come from the imported external
        # statistic (waterinfo_sensor:<ts_id>), which is stamped at the true
        # measurement time. The live entity only carries the current value.
        self._update_attrs_from_coordinator()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._update_attrs_from_coordinator()
        self.async_write_ha_state()

    def _update_attrs_from_coordinator(self) -> None:
        """Populate state and attributes from the latest coordinator data."""
        data = self.coordinator.data or {}
        latest: dict[str, Any] = data.get("latest", {}) or {}
        metadata: dict[str, Any] = data.get("metadata", {}) or {}

        self._attr_native_value = latest.get("value")
        self._attr_native_unit_of_measurement = metadata.get("unitsymbol") or None
        self._attr_attribution = _attribution(metadata)

        ts_id = str(
            self._entry.options.get(CONF_TS_ID, self._entry.data.get(CONF_TS_ID, DEFAULT_TS_ID))
        )

        self._attr_extra_state_attributes = {
            ATTR_TS_ID: ts_id,
            ATTR_STATION_NAME: metadata.get("station_name"),
            ATTR_STATION_NO: metadata.get("station_no"),
            ATTR_TS_NAME: metadata.get("ts_name"),
            ATTR_TS_SHORTNAME: metadata.get("ts_shortname"),
            ATTR_PARAMETER_NAME: metadata.get("parameter_name"),
            ATTR_UNIT_NAME: metadata.get("unitname"),
            ATTR_TIMESTAMP: _format_local(latest.get("timestamp"), self._tz),
            "measurement_time": _format_local(latest.get("timestamp"), self._tz),
            "data_age_minutes": latest.get("data_age_minutes"),
            ATTR_INTERPOLATION_TYPE: latest.get("interpolation_type"),
            ATTR_QUALITY_CODE: latest.get("quality_code"),
            ATTR_QUALITY_CODE_NAME: latest.get("quality_code_name"),
            ATTR_QUALITY_CODE_DESCRIPTION: latest.get("quality_code_description"),
            ATTR_LAST_UPDATED: latest.get("fetched_at"),
            ATTR_STATISTIC_ID: getattr(self.coordinator, "statistic_id", None),
        }
        # Exposed as latitude / longitude so the entity shows on the map card.
        if metadata.get("latitude") is not None and metadata.get("longitude") is not None:
            self._attr_extra_state_attributes[ATTR_LATITUDE] = metadata["latitude"]
            self._attr_extra_state_attributes[ATTR_LONGITUDE] = metadata["longitude"]

    @property
    def available(self) -> bool:
        """Return True if the coordinator succeeded and has a value."""
        return bool(self.coordinator.last_update_success and (self.coordinator.data or {}).get("latest"))


class WaterinfoLastPublishedSensor(CoordinatorEntity[WaterinfoCoordinator], SensorEntity):
    """When Waterinfo last published a value for the series.

    Stays available while the API is reachable, even when the look-back window
    is empty, so an outage at the station is visible.
    """

    _attr_has_entity_name = False
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: WaterinfoCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_last_published"
        self._attr_name = f"{entry.title} last published"

    @property
    def native_value(self) -> datetime | None:
        """Return the time of the most recent published value."""
        return (self.coordinator.data or {}).get("last_published")


def _format_local(timestamp: str | None, tz: ZoneInfo) -> str | None:
    if not timestamp:
        return None
    try:
        dt = datetime.fromisoformat(str(timestamp).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            return str(timestamp)
        return dt.astimezone(tz).strftime("%Y-%m-%d %H:%M:%S %Z")
    except Exception:
        return str(timestamp)
