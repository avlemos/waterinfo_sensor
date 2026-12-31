# Waterinfo Sensor

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs)
[![Open in My Home Assistant](https://img.shields.io/badge/Open%20in-My%20Home%20Assistant-41BDF5.svg?logo=homeassistant&logocolor=white)](https://my.home-assistant.io/redirect/hacs_repository/?owner=avlemos&repository=waterinfo_sensor&category=integration)

A Home Assistant custom integration that fetches a [waterinfo.be](https://waterinfo.be)
(VMM — Flanders Environment Agency) time series into a sensor, on a configurable
interval.

It talks directly to the VMM KIWIS REST endpoint with `aiohttp`, so it has **no
external Python dependencies** beyond Home Assistant itself (no `pywaterinfo`,
no `pandas`).

## Features

- Configurable **time series ID** (`ts_id`, default `328362042` — the 15-minute
  water level *Pv.15* at Gontrode/Molenbeek).
- Configurable **update interval** (default 15 minutes).
- Configurable **look-back window** (default 24 hours). Waterinfo publishes
  readings with a delay of several hours, so the integration looks back over a
  window and picks the most recent published value. If the window is empty
  (the station has stopped publishing, or the series only updates rarely, such
  as a yearly maximum), the sensor keeps showing the last published value with
  its measurement time instead of becoming unavailable.
- Automatic station / parameter / unit metadata attached as sensor attributes,
  including the station location (for the map card) and data attribution.
- A diagnostic **last published** sensor that shows when the station last
  reported.
- **Long-term statistics at true measurement timestamps** — every poll imports
  the fetched 15-minute readings as hourly statistics (mean / min / max), so
  history charts plot values at when Waterinfo actually measured them, not at
  the HA fetch time. See [Long-term statistics](#long-term-statistics).
- UI config flow + options flow.

## Installation

### via HACS or the Marketplace

Search for **Waterinfo Sensor** in **HACS → Integrations** (Home Assistant
before 2026.11) or in the **Marketplace** (Home Assistant 2026.11+), click
**Install** / **Download**, and restart Home Assistant. Then add the sensor via
**Settings → Devices & Services → Add Integration** → **Waterinfo Sensor**.

<!-- ha-marketplace:exclude-start -->
### via HACS as a custom repository

Use this if you installed before the integration joined the default catalog, or
to track development between releases:

1. Add this repository to HACS as a **custom repository**:
   **HACS → Integrations → ⋮ → Custom repositories**, paste the repository URL,
   category **Integration**, and add.
2. Click **Install**.
3. Restart Home Assistant.
4. **Settings → Devices & Services → Add Integration** → **Waterinfo Sensor**.
<!-- ha-marketplace:exclude-end -->

### Manual

1. Copy the `waterinfo_sensor` folder from `custom_components/` into your own
   `custom_components/` directory.
2. Restart Home Assistant.
3. **Settings → Devices & Services → Add Integration** → **Waterinfo Sensor**.

## Configuration

The integration is configured through the UI:

| Option | Default | Description |
|---|---|---|
| Name | `Waterinfo` | Sensor name |
| `ts_id` | `328362042` | Time series ID (variable + location + frequency) |
| Update interval | `15` min | How often to pull new data |
| Look-back window | `24` h | How far back to look for the latest published value |
| Timezone | `Europe/Brussels` | Timezone for the `timestamp` attribute |

The `ts_id` is validated against waterinfo.be when the entry is created. Change
the other options later via **Settings → Devices & Services → Waterinfo Sensor →
Configure**. The `ts_id` is fixed once the entry is created (it identifies the
long-term statistic); to track a different series, add another entry.

## Sensor attributes

| Attribute | Description |
|---|---|
| `measurement_time` / `timestamp` | When Waterinfo took the measurement (local time) |
| `data_age_minutes` | How stale the reading is (now − measurement time) |
| `quality_code` / `quality_code_name` / `quality_code_description` | VMM quality flag |
| `station_name` / `station_no` | Measurement station |
| `ts_name` / `ts_shortname` | Time series name / short name |
| `parameter_name` | Measured parameter (e.g. `H` = water level) |
| `unit_name` | Unit (e.g. `meter`) |
| `ts_id` | The configured time series id |
| `statistic_id` | The long-term statistic id (e.g. `waterinfo_sensor:328362042`) |
| `last_updated` | When Home Assistant fetched the value (UTC ISO) |
| `latitude` / `longitude` | Station location, so the sensor shows on the **Map** card |
| `attribution` | Who owns and provides the data (e.g. *Provincie Oost-Vlaanderen via VMM*) |

### Last published sensor

Each entry also creates a diagnostic timestamp sensor, `<name> last published`,
holding the time of the most recent value Waterinfo has for the series. It stays
available while the API is reachable, so when a station stops publishing you can
see how long ago it last reported. It uses the newest reading from the normal
poll; only when the window is empty does it make two extra small requests (the
series coverage, then the last published value for the main sensor).

## Long-term statistics

The integration imports every fetched reading into Home Assistant's long-term
statistics under a separate statistic id of the form

```
waterinfo_sensor:<ts_id>
```

(for the default series: `waterinfo_sensor:328362042`). The live sensor entity
only carries the current value; the accurate, measurement-time history lives in
this statistic.

How it works:

- On every poll, the look-back window's 15-minute points are aggregated into
  **hourly** buckets (`mean`, `min`, `max`) and imported via Home Assistant's
  `async_add_external_statistics`. Importing is an upsert keyed by
  `(statistic_id, start)`, so overlapping hours are simply updated — there is no
  double-counting and it is safe across restarts.
- Hours with missing samples are skipped. The expected number of samples per
  hour is inferred from the median interval between the fetched timestamps, and
  any hour holding fewer samples is left out; a later poll imports it once it is
  complete. Stations that skip readings therefore produce gaps in the
  statistics instead of misleading flat hours.
- The live sensor has no `state_class`, so HA does not auto-generate fetch-time
  statistics that would duplicate the accurate import.

Plot it with a **Statistics graph** card:

```yaml
type: statistics-graph
chart_type: line
period: hour
stat_types:
  - mean
  - min
  - max
entities:
  - statistic_id: waterinfo_sensor:328362042
    name: Water level (m)
```

You find the statistic id for any configured series in the sensor's
`statistic_id` attribute (Developer Tools → States).

### Backfilling history

The normal poll only imports the recent look-back window (default 24 h). To fill
older history, use the `waterinfo_sensor.backfill_statistics` service:

```yaml
action: waterinfo_sensor.backfill_statistics
data:
  start: "2026-01-01T00:00:00"
  end: "2026-08-21T00:00:00"
  # config_entry: <entry id>   # optional: backfill only one configured sensor
```

It fetches the range in 31-day chunks and imports the hourly statistics, with
the same partial-hour skipping as the normal poll. The range is provided in
your local time and is converted to UTC internally.
Re-running the same range is safe (upsert). Find the service under
**Developer Tools → Services**.

## About timing

Home Assistant records a sensor's state at the moment it **fetches** the value.
The sensor's built-in `last_updated` is therefore the fetch time, not the
measurement time. Because Waterinfo publishes readings several hours late, the
sensor exposes the true measurement time as the `measurement_time` / `timestamp`
attribute and the staleness as `data_age_minutes`. For history charts, use the
imported [long-term statistics](#long-term-statistics) instead of the entity's
"last updated".

## Lovelace example

```yaml
type: vertical-stack
title: Water level - Gontrode/Molenbeek
cards:
  - type: gauge
    name: Water level
    entity: sensor.gontrode_molenbeek
    min: 9.5
    max: 10.5
    needle: true
  - type: entities
    entities:
      - entity: sensor.gontrode_molenbeek
        name: Water level
      - entity: sensor.gontrode_molenbeek
        attribute: measurement_time
        name: Measured at
      - entity: sensor.gontrode_molenbeek
        attribute: quality_code_name
        name: Quality
  - type: statistics-graph
    chart_type: line
    period: hour
    stat_types: [mean, min, max]
    entities:
      - statistic_id: waterinfo_sensor:328362042
        name: Water level (m)
```

## Finding other ts_id values

Each `ts_id` defines a variable + location + frequency combination. Browse and
search available series on [waterinfo.be](https://waterinfo.be), or use the VMM
KIWIS `getTimeseriesList` / `getTimeseriesValueLayer` requests documented at
<https://fluves.github.io/pywaterinfo/>.

## Development

The tests cover the Home Assistant-free modules (`statistics.py`,
`waterinfo.py`), so plain pytest suffices — no HA install needed:

```bash
python3 -m pip install pytest
python3 -m pytest tests/
```

## License

[MIT](LICENSE)
