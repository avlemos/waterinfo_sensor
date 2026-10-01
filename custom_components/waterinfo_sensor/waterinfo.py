"""Async client for the Waterinfo (VMM) KIWIS API.

This wraps the same endpoint that ``pywaterinfo`` uses, but with ``aiohttp`` so it
runs natively inside Home Assistant's event loop without any extra dependencies.

Endpoint reference:
    https://download.waterinfo.be/tsmdownload/KiWIS/KiWIS
    service=kisters, type=QueryServices, format=json, datasource=1
    request=getTimeseriesValues  -> time series data
    request=getTimeseriesList    -> metadata (station, parameter, unit)
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from .const import BASE_URL, DATASOURCE

_LOGGER = logging.getLogger(__name__)

# Return fields requested for each measurement row.
RETURN_FIELDS = [
    "Timestamp",
    "Value",
    "Interpolation Type",
    "Quality Code",
    "Quality Code Name",
    "Quality Code Description",
]

# Metadata fields requested once per time series.
METADATA_FIELDS = [
    "ts_id",
    "ts_name",
    "ts_shortname",
    "station_no",
    "station_name",
    "stationparameter_name",
    "parametertype_name",
    "ts_unitsymbol",
    "ts_unitname",
    "station_latitude",
    "station_longitude",
    "coverage",  # returned as "from" / "to" columns
    "ca_sta",  # station custom attributes, incl. "dataowner" / "dataprovider"
]


class WaterinfoError(Exception):
    """Raised when the Waterinfo API returns an error or unexpected payload."""


def _parse_utc(ts: Any) -> datetime | None:
    """Parse a KIWIS UTC timestamp string into an aware datetime."""
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _parse_float(value: Any) -> float | None:
    """Parse a KIWIS numeric string, returning None if empty or invalid."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _period_from_hours(hours: int) -> str:
    """Convert a number of hours to a valid KIWIS ISO-8601 period string."""
    hours = int(hours)
    if hours % 24 == 0 and hours > 0:
        return f"P{hours // 24}D"
    return f"PT{hours}H"


def _format_kiwis_dt(dt: datetime) -> str:
    """Format an aware datetime as a KIWIS ``from``/``to`` parameter value.

    Uses a ``Z`` suffix: KIWIS ignores a numeric ``+0000`` offset and reads the
    time as Europe/Brussels local time, shifting the window by 1-2 hours.
    """
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class WaterinfoClient:
    """Thin async wrapper around the KIWIS ``getTimeseriesValues`` request."""

    def __init__(self, session: Any, base_url: str = BASE_URL) -> None:
        self._session = session
        self._base_url = base_url

    async def _get(self, params: dict[str, str]) -> Any:
        """Perform a single KIWIS GET request and return parsed JSON."""
        try:
            async with self._session.get(self._base_url, params=params) as resp:
                if resp.status != 200:
                    text = ""
                    try:
                        text = await resp.text()
                    except Exception:
                        pass
                    raise WaterinfoError(
                        f"Waterinfo returned HTTP {resp.status}: {text[:200]}"
                    )
                try:
                    data = await resp.json(content_type=None)
                except Exception as err:
                    raise WaterinfoError(
                        f"Could not decode Waterinfo response: {err}"
                    ) from err
        except WaterinfoError:
            raise
        except Exception as err:  # network / timeout
            raise WaterinfoError(f"Error contacting Waterinfo: {err}") from err

        return data

    async def get_series(
        self,
        ts_id: str,
        *,
        period: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """Return all measurement points for ``ts_id`` in the given window.

        Provide ``period`` (a window ending now, or ending at ``end`` if given)
        or both ``start`` and ``end`` (aware datetimes). Returns a list of point dicts, each with an
        aware UTC ``datetime`` and numeric ``value``. Empty list if no data.
        """
        if period is not None:
            time_params = {"period": period}
            if end is not None:
                time_params["to"] = _format_kiwis_dt(end)
        elif start is not None and end is not None:
            time_params = {
                "from": _format_kiwis_dt(start),
                "to": _format_kiwis_dt(end),
            }
        else:
            raise WaterinfoError("Provide either period or both start and end.")

        params = {
            "service": "kisters",
            "type": "QueryServices",
            "format": "json",
            "datasource": DATASOURCE,
            "timezone": "UTC",
            "request": "getTimeseriesValues",
            "ts_id": str(ts_id),
            "returnfields": ",".join(RETURN_FIELDS),
        }
        params.update(time_params)

        data = await self._get(params)

        if not isinstance(data, list) or not data:
            raise WaterinfoError(f"Unexpected getTimeseriesValues response: {data!r}")

        section = data[0]
        columns = section.get("columns", "").split(",")
        rows = section.get("data", []) or []

        points: list[dict[str, Any]] = []
        for row in rows:
            rec = dict(zip(columns, row))
            value = rec.get("Value")
            try:
                float(value)  # type: ignore[arg-type]
            except (TypeError, ValueError):
                continue
            dt = _parse_utc(rec.get("Timestamp"))
            if dt is None:
                continue
            points.append(
                {
                    "timestamp": rec.get("Timestamp"),
                    "datetime": dt,
                    "value": float(value),  # type: ignore[arg-type]
                    "interpolation_type": rec.get("Interpolation Type"),
                    "quality_code": rec.get("Quality Code"),
                    "quality_code_name": rec.get("Quality Code Name"),
                    "quality_code_description": rec.get("Quality Code Description"),
                }
            )

        if not rows:
            _LOGGER.debug(
                "No Waterinfo data for ts_id=%s in the requested window", ts_id
            )
        return points

    async def get_latest_value(self, ts_id: str, fetch_window_hours: int) -> dict[str, Any]:
        """Return the most recent non-null measurement for ``ts_id``."""
        points = await self.get_series(ts_id, period=_period_from_hours(fetch_window_hours))
        if not points:
            return {}
        latest = points[-1]
        fetched_at = datetime.now(timezone.utc)
        measured_at = latest["datetime"]
        return {
            "value": latest["value"],
            "timestamp": latest["timestamp"],
            "measurement_time_utc": measured_at.isoformat(),
            "data_age_minutes": round((fetched_at - measured_at).total_seconds() / 60.0, 1),
            "interpolation_type": latest.get("interpolation_type"),
            "quality_code": latest.get("quality_code"),
            "quality_code_name": latest.get("quality_code_name"),
            "quality_code_description": latest.get("quality_code_description"),
            "fetched_at": fetched_at.isoformat(),
        }

    async def _get_timeseries_record(
        self, ts_id: str, fields: list[str]
    ) -> dict[str, Any]:
        """Return the ``getTimeseriesList`` record for ``ts_id`` as a dict."""
        params = {
            "service": "kisters",
            "type": "QueryServices",
            "format": "json",
            "datasource": DATASOURCE,
            "timezone": "UTC",
            "request": "getTimeseriesList",
            "ts_id": str(ts_id),
            "returnfields": ",".join(fields),
        }
        data = await self._get(params)

        if not isinstance(data, list) or len(data) < 2:
            return {}
        header, *rows = data
        if not rows:
            return {}
        return dict(zip(header, rows[0]))

    async def get_coverage_end(self, ts_id: str) -> datetime | None:
        """Return the timestamp of the last published value for ``ts_id``."""
        record = await self._get_timeseries_record(ts_id, ["coverage"])
        return _parse_utc(record.get("to"))

    async def get_metadata(self, ts_id: str) -> dict[str, Any]:
        """Return station/parameter/unit metadata for ``ts_id`` (one-time call)."""
        record = await self._get_timeseries_record(ts_id, METADATA_FIELDS)
        if not record:
            return {}
        return {
            "station_name": record.get("station_name", ""),
            "station_no": record.get("station_no", ""),
            "ts_name": record.get("ts_name", ""),
            "ts_shortname": record.get("ts_shortname", ""),
            "parameter_name": record.get("parametertype_name", "")
            or record.get("stationparameter_name", ""),
            "unitsymbol": record.get("ts_unitsymbol", ""),
            "unitname": record.get("ts_unitname", ""),
            "latitude": _parse_float(record.get("station_latitude")),
            "longitude": _parse_float(record.get("station_longitude")),
            "data_owner": record.get("dataowner", ""),
            "data_provider": record.get("dataprovider", ""),
        }
