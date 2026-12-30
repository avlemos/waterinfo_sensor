"""DataUpdateCoordinator for the Waterinfo Sensor integration.

Fetches the latest values at the configured scan interval and imports the
fetched measurements as long-term statistics at their true measurement
timestamps (hourly aggregates).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import DOMAIN
from .statistics import (
    aggregate_hourly,
    build_metadata,
    ceil_to_hour,
    floor_to_hour,
    infer_points_per_hour,
    is_hour_aligned,
)
from .waterinfo import WaterinfoClient, WaterinfoError, _period_from_hours

_LOGGER = logging.getLogger(__name__)

# Chunk size (days) for date-range fetches in the backfill service.
BACKFILL_CHUNK_DAYS = 31


class WaterinfoCoordinator(DataUpdateCoordinator):
    """Fetch the latest Waterinfo value and import statistics."""

    def __init__(
        self,
        hass: HomeAssistant,
        ts_id: str,
        scan_interval_minutes: int,
        fetch_window_hours: int,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN} ({ts_id})",
            update_interval=timedelta(minutes=scan_interval_minutes),
        )
        self._client = WaterinfoClient(async_get_clientsession(hass))
        self._ts_id = str(ts_id)
        self._fetch_window_hours = int(fetch_window_hours)
        self._statistic_id = f"{DOMAIN}:{self._ts_id}"
        self._metadata: dict[str, Any] = {}

    @property
    def statistic_id(self) -> str:
        """Return the long-term statistic id used for accurate history."""
        return self._statistic_id

    @property
    def ts_id(self) -> str:
        return self._ts_id

    async def _ensure_metadata(self) -> None:
        if self._metadata:
            return
        try:
            self._metadata = await self._client.get_metadata(self._ts_id)
        except WaterinfoError as err:
            _LOGGER.warning("Could not load Waterinfo metadata: %s", err)

    def _stat_name(self) -> str:
        meta = self._metadata
        parts = [meta.get("station_name"), meta.get("parameter_name")]
        name = " - ".join(p for p in parts if p)
        return name or f"Waterinfo {self._ts_id}"

    def _unit(self) -> str | None:
        return self._metadata.get("unitsymbol") or None

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch the latest points and import them as statistics."""
        await self._ensure_metadata()
        try:
            points = await self._client.get_series(
                self._ts_id,
                period=_period_from_hours(self._fetch_window_hours),
            )
        except WaterinfoError as err:
            raise UpdateFailed(err) from err

        # Only import hours that are fully inside the look-back window, so a
        # rolling window never overwrites a previously-complete hour at the
        # boundary with a partial one.
        now_utc = datetime.now(timezone.utc)
        window_start = now_utc - timedelta(hours=self._fetch_window_hours)
        min_start = ceil_to_hour(window_start)
        await self._import_statistics(points, min_start=min_start)

        if points:
            latest_point: dict[str, Any] | None = points[-1]
            last_published = latest_point["datetime"]
        else:
            last_published = await self._fetch_last_published()
            latest_point = await self._fetch_point_at(last_published)
        latest_view = self._latest_view(latest_point) if latest_point else {}
        return {
            "points": points,
            "latest": latest_view,
            "metadata": self._metadata,
            "last_published": last_published,
        }

    async def _fetch_last_published(self) -> datetime | None:
        """Look up the last published value's time when the window is empty.

        Only called when the look-back window returned no points, so the
        normal poll costs no extra request.
        """
        try:
            return await self._client.get_coverage_end(self._ts_id)
        except WaterinfoError as err:
            _LOGGER.debug("Could not load coverage for %s: %s", self._ts_id, err)
            return None

    async def _fetch_point_at(self, end: datetime | None) -> dict[str, Any] | None:
        """Fetch the last published point when it is outside the look-back window.

        Keeps the sensor showing the last known value (with its measurement
        time and age) while a station is not publishing, instead of going
        unavailable. Asks for the day ending at the coverage end and keeps the
        newest point.
        """
        if end is None:
            return None
        try:
            points = await self._client.get_series(self._ts_id, period="P1D", end=end)
        except WaterinfoError as err:
            _LOGGER.debug("Could not load last value for %s: %s", self._ts_id, err)
            return None
        return points[-1] if points else None

    @staticmethod
    def _latest_view(latest: dict[str, Any]) -> dict[str, Any]:
        fetched_at = datetime.now(timezone.utc)
        measured_at = latest.get("datetime")
        return {
            "value": latest.get("value"),
            "timestamp": latest.get("timestamp"),
            "measurement_time_utc": measured_at.isoformat() if measured_at else None,
            "data_age_minutes": round((fetched_at - measured_at).total_seconds() / 60.0, 1)
            if measured_at
            else None,
            "interpolation_type": latest.get("interpolation_type"),
            "quality_code": latest.get("quality_code"),
            "quality_code_name": latest.get("quality_code_name"),
            "quality_code_description": latest.get("quality_code_description"),
            "fetched_at": fetched_at.isoformat(),
        }

    async def _import_statistics(
        self,
        points: list[dict[str, Any]],
        min_start: datetime | None = None,
        max_start: datetime | None = None,
    ) -> int:
        """Aggregate points into hourly statistics and import them.

        Hours with fewer samples than the series' cadence implies (interior
        gaps) are skipped; a later poll imports them once they are complete.
        Returns the number of hours handed to the recorder.
        """
        rows = aggregate_hourly(
            points,
            min_start=min_start,
            max_start=max_start,
            min_points=infer_points_per_hour(points),
        )
        if not rows:
            return 0
        return len(rows) if await self._import_rows(rows) else 0

    async def _import_rows(self, rows: list[dict[str, Any]]) -> bool:
        """Import already-aggregated hourly rows with full metadata.

        Returns True if the rows were handed to the recorder.
        """
        if not rows:
            return False
        if not self._metadata:
            # Without metadata the unit is unknown. Registering the statistic
            # with a guessed unit would conflict once the real unit is known,
            # so skip; the next poll re-imports the same window.
            _LOGGER.debug(
                "Skipping statistics import for %s: metadata not loaded yet",
                self._statistic_id,
            )
            return False
        metadata = build_metadata(
            self._statistic_id, self._stat_name(), self._unit(), DOMAIN
        )
        try:
            from homeassistant.components.recorder.statistics import (
                async_add_external_statistics,
            )
        except ImportError:  # pragma: no cover - recorder always present in HA
            _LOGGER.warning("Recorder statistics API not available; skipping import")
            return False
        try:
            async_add_external_statistics(self.hass, metadata, rows)
            _LOGGER.debug(
                "Imported %d hourly statistics for %s", len(rows), self._statistic_id
            )
        except Exception as err:  # validation errors etc. - never break the sensor
            _LOGGER.warning(
                "Could not import Waterinfo statistics for %s: %s",
                self._statistic_id,
                err,
            )
            return False
        return True

    async def backfill(
        self, start: datetime, end: datetime
    ) -> dict[str, Any]:
        """Fetch a historical range and import it as statistics.

        Returns a summary dict with the number of imported hours and points.
        Only fully-covered hours are imported: chunk boundaries are aligned to
        whole hours so no hour is ever split across two imports (which would
        let a partial row overwrite a complete one). Hours with interior gaps
        are skipped like in the normal poll. ``start`` and ``end`` must be
        timezone-aware; the backfill service converts user input before calling.
        """
        await self._ensure_metadata()
        if not self._metadata:
            raise WaterinfoError(
                "Could not load time series metadata; try the backfill again later."
            )
        if start.tzinfo is None or end.tzinfo is None:
            raise WaterinfoError(
                "Backfill start and end must be timezone-aware datetimes."
            )
        start = start.astimezone(timezone.utc)
        end = end.astimezone(timezone.utc)
        if end <= start:
            raise WaterinfoError("End time must be after start time.")

        import_start = ceil_to_hour(start)
        import_end = end if is_hour_aligned(end) else floor_to_hour(end)
        if import_end <= import_start:
            _LOGGER.info(
                "Backfill range %s..%s contains no full hours", start.isoformat(), end.isoformat()
            )
            return {
                "ts_id": self._ts_id,
                "statistic_id": self._statistic_id,
                "points": 0,
                "hours_imported": 0,
            }

        total_points = 0
        imported_hours = 0
        chunk = timedelta(days=BACKFILL_CHUNK_DAYS)
        cursor = import_start
        while cursor < import_end:
            chunk_end = min(cursor + chunk, import_end)
            try:
                points = await self._client.get_series(
                    self._ts_id, start=cursor, end=chunk_end
                )
            except WaterinfoError as err:
                _LOGGER.warning(
                    "Backfill %s..%s failed: %s",
                    cursor.isoformat(), chunk_end.isoformat(), err,
                )
                cursor = chunk_end
                continue
            total_points += len(points)
            # Clip to [cursor, chunk_end): both bounds are hour-aligned, so each
            # full hour is imported by exactly one chunk and never split.
            imported_hours += await self._import_statistics(
                points, min_start=cursor, max_start=chunk_end
            )
            cursor = chunk_end

        return {
            "ts_id": self._ts_id,
            "statistic_id": self._statistic_id,
            "points": total_points,
            "hours_imported": imported_hours,
        }
