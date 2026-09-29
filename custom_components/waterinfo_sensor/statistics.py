"""Helpers to import Waterinfo measurements as HA long-term statistics.

Home Assistant long-term statistics must be aligned to the top of the hour and
carry a timezone-aware ``start``. Waterinfo publishes 15-minute readings, so we
aggregate them into hourly buckets (mean / min / max) and import them via
``async_add_external_statistics``. Importing is an upsert keyed by
``(statistic_id, start)``, so re-importing the same hour is safe.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

_LOGGER = logging.getLogger(__name__)

# Map common Waterinfo units to HA unit classes. Unknown units return None so
# HA derives the class itself (at the cost of a usage-report entry).
_UNIT_CLASS = {
    "mm": "precipitation",
    "°c": "temperature",
    "c": "temperature",
    "m³/s": "volume_flow_rate",
    "m³/h": "volume_flow_rate",
    "%": "humidity",
    "hpa": "pressure",
    "km/u": "speed",
    "km/h": "speed",
    "m/s": "speed",
}


def unit_class_for(unit: str | None) -> str | None:
    """Return the HA unit class for a Waterinfo unit symbol, or None."""
    if not unit:
        return None
    return _UNIT_CLASS.get(str(unit).strip().lower())


def aggregate_hourly(
    points: list[dict[str, Any]],
    min_start: datetime | None = None,
    max_start: datetime | None = None,
) -> list[dict[str, Any]]:
    """Aggregate 15-minute points into hourly statistics rows.

    Each returned row is a ``StatisticData`` dict: ``start`` (aware UTC datetime
    at the top of the hour), ``mean``, ``min``, ``max``.

    ``min_start`` / ``max_start`` (aware UTC datetimes) clip the range to fully-
    covered hours: hours whose start is before ``min_start`` or at/after
    ``max_start`` are skipped. This prevents a rolling look-back window from
    overwriting a previously-complete hour with a partial boundary hour.
    """
    buckets: dict[datetime, list[float]] = defaultdict(list)
    for point in points:
        dt = point.get("datetime")
        value = point.get("value")
        if not isinstance(dt, datetime) or dt.tzinfo is None or value is None:
            continue
        hour_start = dt.replace(minute=0, second=0, microsecond=0)
        if min_start is not None and hour_start < min_start:
            continue
        if max_start is not None and hour_start >= max_start:
            continue
        buckets[hour_start].append(float(value))

    rows: list[dict[str, Any]] = []
    for hour_start, values in sorted(buckets.items()):
        rows.append(
            {
                "start": hour_start,
                "mean": round(sum(values) / len(values), 6),
                "min": min(values),
                "max": max(values),
            }
        )
    return rows


def ceil_to_hour(dt: datetime) -> datetime:
    """Round an aware datetime up to the start of the next whole hour."""
    if dt.minute == 0 and dt.second == 0 and dt.microsecond == 0:
        return dt
    return (dt + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)


def floor_to_hour(dt: datetime) -> datetime:
    """Round a datetime down to the start of its hour."""
    return dt.replace(minute=0, second=0, microsecond=0)


def is_hour_aligned(dt: datetime) -> bool:
    """Return True if a datetime falls exactly on an hour boundary."""
    return dt.minute == 0 and dt.second == 0 and dt.microsecond == 0


def build_metadata(
    statistic_id: str, name: str, unit: str | None, source: str
) -> dict[str, Any]:
    """Build a StatisticMetaData dict for external statistics."""
    metadata: dict[str, Any] = {
        "source": source,
        "statistic_id": statistic_id,
        "name": name or statistic_id,
        "unit_of_measurement": unit or None,
        "has_mean": True,
        "has_sum": False,
        "unit_class": None,  # Keep None for water levels / length measurements
    }
    try:
        # Newer HA versions expect mean_type; older ones do not have it.
        from homeassistant.components.recorder.models import StatisticMeanType
    except ImportError:
        pass
    else:
        metadata["mean_type"] = StatisticMeanType.ARITHMETIC
    return metadata
