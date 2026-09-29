"""Constants for the Waterinfo Sensor integration."""

DOMAIN = "waterinfo_sensor"

# VMM (Flanders Environment Agency) KIWIS endpoint
BASE_URL = "https://download.waterinfo.be/tsmdownload/KiWIS/KiWIS"
DATASOURCE = "1"

# Defaults shown in the config flow
DEFAULT_NAME = "Waterinfo"
DEFAULT_TS_ID = "328362042"
DEFAULT_SCAN_INTERVAL_MIN = 15
# How far back to look for the most recent published value. Waterinfo publishes
# readings with a delay of several hours, so this must be comfortably larger
# than the scan interval. 24h guarantees we always find the latest value.
DEFAULT_FETCH_WINDOW_HOURS = 24
MIN_FETCH_WINDOW_HOURS = 1
MAX_FETCH_WINDOW_HOURS = 168
DEFAULT_TIMEZONE = "Europe/Brussels"

# Config / options keys
CONF_TS_ID = "ts_id"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_FETCH_WINDOW = "fetch_window"
CONF_TIMEZONE = "timezone"

# Sensor attributes
ATTR_TIMESTAMP = "timestamp"
ATTR_QUALITY_CODE = "quality_code"
ATTR_QUALITY_CODE_NAME = "quality_code_name"
ATTR_QUALITY_CODE_DESCRIPTION = "quality_code_description"
ATTR_INTERPOLATION_TYPE = "interpolation_type"
ATTR_STATION_NAME = "station_name"
ATTR_STATION_NO = "station_no"
ATTR_TS_NAME = "ts_name"
ATTR_TS_SHORTNAME = "ts_shortname"
ATTR_PARAMETER_NAME = "parameter_name"
ATTR_TS_ID = "ts_id"
ATTR_UNIT_NAME = "unit_name"
ATTR_LAST_UPDATED = "last_updated"
ATTR_STATISTIC_ID = "statistic_id"
