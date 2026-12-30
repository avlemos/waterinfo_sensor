"""Tests for the KIWIS client helpers (no Home Assistant required).

The payload shapes in the fake-session tests are captured from the live
waterinfo.be KIWIS endpoint.
"""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from waterinfo_sensor.waterinfo import (
    WaterinfoClient,
    WaterinfoError,
    _format_kiwis_dt,
    _parse_float,
    _parse_utc,
    _period_from_hours,
)

UTC = timezone.utc


class _FakeResponse:
    def __init__(self, status: int, payload) -> None:
        self.status = status
        self._payload = payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def text(self) -> str:
        return json.dumps(self._payload)

    async def json(self, content_type=None):
        return self._payload


class _FakeSession:
    """Stands in for the aiohttp session; returns one canned response."""

    def __init__(self, status: int, payload) -> None:
        self._response = _FakeResponse(status, payload)

    def get(self, url, params=None):
        return self._response


class TestPeriodFromHours:
    def test_whole_days(self):
        assert _period_from_hours(24) == "P1D"
        assert _period_from_hours(48) == "P2D"
        assert _period_from_hours(168) == "P7D"

    def test_hours(self):
        assert _period_from_hours(1) == "PT1H"
        assert _period_from_hours(12) == "PT12H"
        assert _period_from_hours(25) == "PT25H"


class TestParseUtc:
    def test_kiwis_timestamp(self):
        dt = _parse_utc("2026-12-30T04:30:00.000Z")
        assert dt == datetime(2026, 12, 30, 4, 30, tzinfo=UTC)

    def test_naive_assumed_utc(self):
        dt = _parse_utc("2026-12-30T04:30:00")
        assert dt == datetime(2026, 12, 30, 4, 30, tzinfo=UTC)

    def test_offset_preserved(self):
        dt = _parse_utc("2026-12-30T04:30:00+01:00")
        assert dt.utcoffset() == timedelta(hours=1)

    def test_invalid(self):
        assert _parse_utc(None) is None
        assert _parse_utc("") is None
        assert _parse_utc("not-a-date") is None


class TestParseFloat:
    def test_valid(self):
        assert _parse_float("10.13") == 10.13
        assert _parse_float(5) == 5.0

    def test_invalid(self):
        assert _parse_float(None) is None
        assert _parse_float("") is None
        assert _parse_float("abc") is None


class TestFormatKiwisDt:
    def test_utc(self):
        assert _format_kiwis_dt(datetime(2026, 12, 30, 10, 0, tzinfo=UTC)) == (
            "2026-12-30T10:00:00Z"
        )

    def test_converts_to_utc(self):
        # Europe/Brussels is UTC+1 in winter, UTC+2 in summer.
        winter = datetime(2026, 1, 15, 12, 0, tzinfo=ZoneInfo("Europe/Brussels"))
        assert _format_kiwis_dt(winter) == "2026-01-15T11:00:00Z"
        summer = datetime(2026, 7, 15, 12, 0, tzinfo=ZoneInfo("Europe/Brussels"))
        assert _format_kiwis_dt(summer) == "2026-07-15T10:00:00Z"


class TestGetSeries:
    def test_parses_kiwis_payload(self):
        payload = [
            {
                "ts_id": "328362042",
                "rows": "2",
                "columns": "Timestamp,Value,Quality Code Name",
                "data": [
                    ["2026-12-30T09:00:00.000Z", 10.13, "GoodExt"],
                    ["2026-12-30T10:00:00.000Z", 10.101, "GoodExt"],
                ],
            }
        ]
        client = WaterinfoClient(_FakeSession(200, payload))
        points = asyncio.run(client.get_series("328362042", period="PT6H"))
        assert [p["value"] for p in points] == [10.13, 10.101]
        assert points[0]["datetime"] == datetime(2026, 12, 30, 9, 0, tzinfo=UTC)
        assert points[0]["quality_code_name"] == "GoodExt"

    def test_empty_window_returns_no_points(self):
        payload = [
            {
                "ts_id": "328362042",
                "rows": "0",
                "columns": "Timestamp,Value",
                "data": [],
            }
        ]
        client = WaterinfoClient(_FakeSession(200, payload))
        assert asyncio.run(client.get_series("328362042", period="P1D")) == []

    def test_error_payload_raises(self):
        payload = {"type": "error", "code": "InvalidParameterValue"}
        client = WaterinfoClient(_FakeSession(200, payload))
        with pytest.raises(WaterinfoError):
            asyncio.run(client.get_series("999999999", period="PT6H"))

    def test_skips_rows_with_invalid_values(self):
        payload = [
            {
                "ts_id": "328362042",
                "rows": "3",
                "columns": "Timestamp,Value",
                "data": [
                    ["2026-12-30T09:00:00.000Z", 10.13],
                    ["2026-12-30T09:15:00.000Z", ""],
                    ["2026-12-30T09:30:00.000Z", None],
                ],
            }
        ]
        client = WaterinfoClient(_FakeSession(200, payload))
        points = asyncio.run(client.get_series("328362042", period="PT6H"))
        assert [p["value"] for p in points] == [10.13]


class TestTsIdExists:
    """Validation used by the config flow; payloads captured from the live API."""

    def test_existing_ts_id(self):
        client = WaterinfoClient(_FakeSession(200, [["ts_id"], ["328362042"]]))
        assert asyncio.run(client.ts_id_exists("328362042")) is True

    def test_unknown_numeric_ts_id(self):
        # Live API: HTTP 200 with ["No matches."]
        client = WaterinfoClient(_FakeSession(200, ["No matches."]))
        assert asyncio.run(client.ts_id_exists("999999999")) is False

    def test_malformed_ts_id(self):
        # Live API: HTTP 500 with an InvalidParameterValue error payload.
        payload = {
            "type": "error",
            "code": "InvalidParameterValue",
            "message": "Parameter ts_id must contain one or more valid numbers.",
        }
        client = WaterinfoClient(_FakeSession(500, payload))
        assert asyncio.run(client.ts_id_exists("abc")) is False

    def test_empty_ts_id(self):
        # Live API: HTTP 500 with a MissingParameterValue error payload.
        payload = {
            "type": "error",
            "code": "MissingParameterValue",
            "message": "This datasource does not allow getTimeseriesList requests without filters, please add a filter.",
        }
        client = WaterinfoClient(_FakeSession(500, payload))
        assert asyncio.run(client.ts_id_exists("")) is False

    def test_server_error_raises(self):
        # A genuine server failure must not be reported as "unknown ts_id".
        client = WaterinfoClient(_FakeSession(500, "Internal Server Error"))
        with pytest.raises(WaterinfoError):
            asyncio.run(client.ts_id_exists("328362042"))
