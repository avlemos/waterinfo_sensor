"""Tests for the pure statistics helpers (no Home Assistant required)."""

from datetime import datetime, timezone

from waterinfo_sensor.statistics import (
    aggregate_hourly,
    ceil_to_hour,
    floor_to_hour,
    infer_points_per_hour,
    is_hour_aligned,
)

UTC = timezone.utc


def _point(hour: int, minute: int, value: float, day: int = 1) -> dict:
    return {
        "datetime": datetime(2026, 1, day, hour, minute, tzinfo=UTC),
        "value": value,
    }


def _hour_points(hour: int, values: list[float], day: int = 1) -> list[dict]:
    """Points at :00/:15/:30/:45 within ``hour``."""
    return [
        _point(hour, minute, value, day)
        for minute, value in zip((0, 15, 30, 45), values)
    ]


class TestAggregateHourly:
    def test_basic_bucket(self):
        rows = aggregate_hourly(_hour_points(10, [1.0, 2.0, 3.0, 4.0]))
        assert len(rows) == 1
        row = rows[0]
        assert row["start"] == datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
        assert row["mean"] == 2.5
        assert row["min"] == 1.0
        assert row["max"] == 4.0

    def test_hours_sorted(self):
        points = _hour_points(11, [1.0]) + _hour_points(10, [2.0])
        rows = aggregate_hourly(points)
        assert [row["start"].hour for row in rows] == [10, 11]

    def test_min_start_clips_earlier_hours(self):
        points = _hour_points(9, [1.0]) + _hour_points(10, [2.0])
        rows = aggregate_hourly(
            points, min_start=datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
        )
        assert [row["start"].hour for row in rows] == [10]

    def test_max_start_clips_later_hours(self):
        points = _hour_points(9, [1.0]) + _hour_points(10, [2.0])
        rows = aggregate_hourly(
            points, max_start=datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
        )
        assert [row["start"].hour for row in rows] == [9]

    def test_min_points_skips_partial_hours(self):
        points = _hour_points(10, [1.0, 2.0, 3.0])  # only 3 of 4 samples
        assert aggregate_hourly(points, min_points=4) == []
        assert len(aggregate_hourly(points, min_points=3)) == 1
        assert len(aggregate_hourly(points)) == 1  # no filter -> kept

    def test_invalid_points_ignored(self):
        points = _hour_points(10, [1.0, 2.0, 3.0, 4.0])
        points.append({"datetime": None, "value": 5.0})
        points.append({"datetime": datetime(2026, 1, 1, 10, 30), "value": 6.0})  # naive
        points.append(
            {"datetime": datetime(2026, 1, 1, 10, 45, tzinfo=UTC), "value": None}
        )
        rows = aggregate_hourly(points)
        assert len(rows) == 1
        assert rows[0]["max"] == 4.0

    def test_mean_rounded_to_six_decimals(self):
        rows = aggregate_hourly(_hour_points(10, [1.0, 2.0, 2.0, 2.0]))
        assert rows[0]["mean"] == round(7.0 / 4.0, 6)


class TestInferPointsPerHour:
    def test_quarter_hourly(self):
        points = []
        for hour in (10, 11):
            points += _hour_points(hour, [1.0, 2.0, 3.0, 4.0])
        assert infer_points_per_hour(points) == 4

    def test_half_hourly(self):
        points = [_point(10, 0, 1.0), _point(10, 30, 2.0), _point(11, 0, 3.0)]
        assert infer_points_per_hour(points) == 2

    def test_hourly(self):
        points = [_point(10, 0, 1.0), _point(11, 0, 2.0), _point(12, 0, 3.0)]
        assert infer_points_per_hour(points) == 1

    def test_gaps_do_not_change_median(self):
        # 15-minute cadence with some missing samples (30-minute deltas).
        points = [
            _point(10, 0, 1.0),
            _point(10, 15, 2.0),
            _point(10, 45, 3.0),  # gap: 30 min
            _point(11, 0, 4.0),
            _point(11, 15, 5.0),
            _point(11, 30, 6.0),
            _point(12, 0, 7.0),  # gap: 30 min
            _point(12, 15, 8.0),
        ]
        assert infer_points_per_hour(points) == 4

    def test_majority_gaps_err_towards_importing(self):
        # Mostly hourly deltas with a single 15-minute one: the median interval
        # overestimates the cadence, so the result must not over-skip.
        points = [_point(10, 0, 1.0), _point(10, 15, 2.0)]
        points += [_point(hour, 0, 1.0) for hour in (11, 12, 13, 14)]
        assert infer_points_per_hour(points) == 1

    def test_too_few_points(self):
        assert infer_points_per_hour([]) is None
        assert infer_points_per_hour([_point(10, 0, 1.0)]) is None

    def test_duplicate_timestamps(self):
        points = [_point(10, 0, 1.0), _point(10, 0, 2.0)]
        assert infer_points_per_hour(points) is None

    def test_ignores_points_without_datetime(self):
        points = [{"value": 1.0}, {"datetime": None, "value": 2.0}]
        assert infer_points_per_hour(points) is None


class TestPartialHourWorkflow:
    """The coordinator's poll path: infer cadence, then skip incomplete hours."""

    def test_gappy_hour_excluded_complete_hours_kept(self):
        points = []
        for hour in (8, 9, 10, 11):
            points += _hour_points(hour, [1.0, 2.0, 3.0, 4.0])
        # Station skipped two samples in hour 10.
        points = [
            p
            for p in points
            if not (
                p["datetime"].hour == 10 and p["datetime"].minute in (15, 30)
            )
        ]
        min_points = infer_points_per_hour(points)
        assert min_points == 4
        rows = aggregate_hourly(points, min_points=min_points)
        assert [row["start"].hour for row in rows] == [8, 9, 11]

    def test_sparse_series_unaffected(self):
        # A yearly-maximum style series: one point per fetch window cannot be
        # cadence-checked and must still be imported.
        points = [_point(10, 0, 42.0)]
        min_points = infer_points_per_hour(points)
        assert min_points is None
        rows = aggregate_hourly(points, min_points=min_points)
        assert len(rows) == 1
        assert rows[0]["mean"] == 42.0


class TestHourAlignment:
    def test_ceil_to_hour(self):
        assert ceil_to_hour(datetime(2026, 1, 1, 10, 0, tzinfo=UTC)) == datetime(
            2026, 1, 1, 10, 0, tzinfo=UTC
        )
        assert ceil_to_hour(
            datetime(2026, 1, 1, 10, 0, 1, tzinfo=UTC)
        ) == datetime(2026, 1, 1, 11, 0, tzinfo=UTC)
        assert ceil_to_hour(datetime(2026, 1, 1, 10, 30, tzinfo=UTC)) == datetime(
            2026, 1, 1, 11, 0, tzinfo=UTC
        )

    def test_floor_to_hour(self):
        assert floor_to_hour(datetime(2026, 1, 1, 10, 45, tzinfo=UTC)) == datetime(
            2026, 1, 1, 10, 0, tzinfo=UTC
        )

    def test_is_hour_aligned(self):
        assert is_hour_aligned(datetime(2026, 1, 1, 10, 0, tzinfo=UTC))
        assert not is_hour_aligned(datetime(2026, 1, 1, 10, 0, 1, tzinfo=UTC))
        assert not is_hour_aligned(datetime(2026, 1, 1, 10, 30, tzinfo=UTC))
